"""Run trusted task callbacks in a configured local Python without installing the CLI there."""
from contextlib import ExitStack, contextmanager
from functools import lru_cache, partial
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from types import ModuleType, SimpleNamespace


def configured_python(config):
    target = config.get('compute', {}).get('target', {})
    return target.get('python') if target.get('mode') == 'local' else None


def executable(python):
    name = os.path.expanduser(python)
    if os.sep in name and not os.path.isabs(name):
        from anysolvers.core import common
        name = str(common.ROOT / name)
    path = shutil.which(name)
    if path is None:
        raise ValueError('local task Python is not executable: ' + python)
    # Keep the venv's symlink, even when its target is the system interpreter.
    return os.path.abspath(path)


@contextmanager
def callbacks(python):
    """Keep each trusted module and its episode state alive until the operation completes."""
    if not python:
        yield None
        return
    with ExitStack() as stack:
        open_module = lru_cache(maxsize=None)(partial(_open, stack, executable(python)))

        def load(path, names, **options):
            return open_module(path, tuple(names), **options)

        yield load


def _open(stack, python, path, names, *, package=None, override=None):
    process = subprocess.Popen([python, '-B', __file__], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               text=True, encoding='utf-8', start_new_session=True)

    def close():
        if process.stdout.closed:
            return
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
        process.stdout.close()
        try:
            process.stdin.close()
        except BrokenPipeError:
            pass

    stack.callback(close)

    def call(name, *args):
        try:
            process.stdin.write(json.dumps([name, args], allow_nan=False) + '\n')
            process.stdin.flush()
            line = process.stdout.readline()
            if not line:
                raise RuntimeError('local task Python exited while running ' + name)
            error, value = json.loads(line)
        except BaseException:
            # A scorer deadline can interrupt the read while the worker is still in user code.
            close()
            raise
        if error:
            exception = {'ValueError': ValueError, 'TypeError': TypeError, 'KeyError': KeyError}
            raise exception.get(error, RuntimeError)(value)
        return value

    call('load', str(path), names, package, str(override) if override else None)
    return SimpleNamespace(**{name: partial(call, name) for name in names})


def _serve():
    # Preserve the protocol pipe even if native libraries print directly to stdout.
    reply = os.fdopen(os.dup(sys.stdout.fileno()), 'w', encoding='utf-8')
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    state = None
    for line in sys.stdin.buffer:
        name, args = json.loads(line)
        try:
            if name == 'load':
                path, names, package, override = args
                if package:
                    spec = importlib.util.spec_from_file_location('_anysolvers_local_runner',
                                                                  Path(__file__).with_name('runner.py'))
                    runner = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(runner)
                    module = runner.load_package_evaluator(path, package)
                else:
                    module = ModuleType('anysolvers_benchmark')
                    module.__file__ = path
                    exec(compile(Path(override or path).read_bytes(), path, 'exec'), module.__dict__)
                for required in names:
                    if not callable(getattr(module, required, None)):
                        raise ValueError(f'{path} missing callback: {required}')
                result = None
            else:
                if name in ('step', 'score_episode'):
                    args[0] = state
                elif name == 'load_cases':
                    args[0] = [Path(path) for path in args[0]]
                result = getattr(module, name)(*args)
                # Trusted episode state can be any Python object. Only the observation
                # and terminal flag cross the pipe. Each reset starts a fresh episode.
                if name in ('reset', 'step'):
                    size = 2 if name == 'reset' else 3
                    if not isinstance(result, (list, tuple)) or len(result) != size:
                        raise RuntimeError('invalid environment transition from ' + name)
                    state = result[0]
                    result = [None, *result[1:]]
                elif name == 'validate_input':
                    result = None
            try:
                response = json.dumps([None, result], allow_nan=False)
            except (ValueError, TypeError) as exc:
                raise RuntimeError(f'{name} returned invalid JSON: {exc}') from exc
        except Exception as exc:
            kind = next((t.__name__ for t in (ValueError, TypeError, KeyError) if isinstance(exc, t)), 'RuntimeError')
            response = json.dumps([kind, str(exc)])
        print(response, file=reply, flush=True)


if __name__ == '__main__':
    # Keep Python's implicit script directory out of the task's top-level imports.
    if not getattr(sys.flags, 'safe_path', False) and sys.path[:1] == [str(Path(__file__).resolve().parent)]:
        del sys.path[0]
    _serve()
