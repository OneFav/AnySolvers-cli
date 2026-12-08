"""Stable anysolv launcher: select a method before loading any of its CLI code."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

import anysolv_versions as versions


STUDY = re.compile(r'[a-z][a-z0-9-]{0,63}')
BATCH = re.compile(r'[a-z][a-z0-9-]{0,63}/(?:00[1-9]|0[1-9][0-9]|[1-9][0-9]{2,})')
SWITCHES = {'--help', '-h', '--new-batch', '--remote-stopped', '--probe', '--details', '--cases'}


def _source(cwd):
    configured = os.environ.get('ANYSOLVERS_ENGINE_ROOT')
    if configured:
        return Path(configured).expanduser().resolve()
    for root in (cwd, *cwd.parents, Path(__file__).resolve().parent):
        if versions.engine_cli(root):
            return root
    return None


def _workspace(cwd):
    for directory in (cwd, *cwd.parents):
        if directory.parent.parent.name == 'runs' and BATCH.fullmatch(directory.parent.name + '/' + directory.name):
            if (directory / 'run.yaml').is_file() or (directory / 'method.json').is_file():
                return directory
    return None


def _run_argument(args, project):
    """Read only the batch address; leave candidate argv and method-specific options untouched."""
    if not args:
        return None
    family = args[0]
    words = args[1:]
    if '--' in words:
        words = words[:words.index('--')]
    # Explicit bindings work for every method, including options unknown to the
    # launcher. In eva, everything after the candidate executable is its argv.
    values = iter(words)
    requested = None
    for value in values:
        if value == '--run':
            requested = next(values, None)
        elif value.startswith('--run='):
            requested = value.split('=', 1)[1]
        elif family == 'eva':
            if value in ('--dataset', '--parent', '--id', '--session'):
                next(values, None)
            elif not value.startswith('-'):
                break
    if requested is not None:
        return requested
    if family in ('benchmark', 'study', 'wiki', 'archive', 'eva', 'method'):
        return None
    if family not in ('status', 'research', 'result', 'run', 'session', 'measure', 'sources'):
        # A method extension can put its batch after a subcommand or switch.
        return next((word for word in words if BATCH.fullmatch(word)), None)
    action = None
    if words:
        token = words[0]
        if family in ('result', 'run', 'session'):
            action = token
        elif family == 'research' and not token.startswith('-') and '/' not in token:
            action = token
    if family in ('session', 'research') and action in ('record', 'checkpoint'):
        return None
    values = iter(words[1:] if action else words)
    switches = SWITCHES
    if family == 'measure' or (family == 'result' and action == 'measure'):
        switches = switches - {'--details'}  # measure --details takes an evaluation ID
    first = None
    for value in values:
        if value.startswith('-'):
            if value not in switches and '=' not in value:
                next(values, None)
        else:
            first = value
            break
    if first and BATCH.fullmatch(first):
        return first
    if family == 'run' and action == 'init' and first and STUDY.fullmatch(first) and '--new-batch' not in args:
        study = project / 'runs' / first
        if study.is_dir() and not study.is_symlink():
            batches = [p for p in study.iterdir() if BATCH.fullmatch(first + '/' + p.name)
                       and (p / 'state.json').is_file()]
            if batches:
                return first + '/' + max(batches, key=lambda p: int(p.name)).name
    return None


def _batch_pin(project, run):
    if not run or not BATCH.fullmatch(run):
        return None
    directory = project / 'runs' / run
    file = directory / 'method.json'
    if file.resolve() != file:
        raise ValueError('symlink in batch method path: ' + str(file))
    if file.exists():
        pin = json.loads(file.read_text())
    elif (directory / 'state.json').is_symlink():
        raise ValueError('symlink in batch state path')
    elif (directory / 'state.json').exists():
        pin = json.loads((directory / 'state.json').read_text()).get('method')
        if pin is None:
            return None
    else:
        return None
    if not isinstance(pin, dict) or not re.fullmatch(r'[0-9a-f]{40}', str(pin.get('commit', ''))):
        raise ValueError('invalid stored method pin: ' + str(file))
    return pin


def _selection(args, source, cwd):
    workspace = _workspace(cwd)
    project_env = os.environ.get('ANYSOLVERS_PROJECT_ROOT')
    if project_env:
        project = Path(project_env).expanduser().resolve()
    elif workspace:
        project = workspace.parents[2]
    else:
        project = next((p for p in (cwd, *cwd.parents) if (p/'runs').is_dir() or (p/'benchmarks').is_dir()), cwd)
    workspace_run = None
    if workspace:
        if project != workspace.parents[2]:
            raise ValueError('working directory differs from the bound project')
        workspace_run = workspace.parent.name + '/' + workspace.name
    bound_run = os.environ.get('ANYSOLVERS_RUN') or workspace_run
    if workspace_run and bound_run != workspace_run:
        raise ValueError('working directory differs from the bound run')
    requested = _run_argument(args, project)
    batch = _batch_pin(project, requested or bound_run)
    bound = _batch_pin(project, bound_run) if bound_run and requested and requested != bound_run else None
    shell_commit = os.environ.get('ANYSOLVERS_METHOD_COMMIT')
    pins = [p for p in (batch, bound) if p is not None]
    if shell_commit:
        pins.append({'commit': shell_commit, 'ref': os.environ.get('ANYSOLVERS_METHOD_REF')})
    frozen = versions.method_home() / 'versions'
    if cwd.is_relative_to(frozen) and cwd != frozen:
        checkout = frozen / cwd.relative_to(frozen).parts[0]
        pins.append(versions.pin_version(checkout))
    if project.is_relative_to(frozen) and args[:2] != ['method', 'which'] and not any(
            flag in ('--help', '-h') for flag in args[:3]):
        raise ValueError('set ANYSOLVERS_PROJECT_ROOT to a project outside the immutable method checkout')
    if len({p['commit'] for p in pins}) > 1:
        raise ValueError('requested batch and active shell are bound to different method commits')
    if pins:
        pin = pins[0]
    elif os.environ.get('ANYSOLVERS_ENGINE_ROOT'):
        # Local development explicitly targets this checkout. Freeze it for a batch or shell binding.
        if source is None or not versions.engine_cli(source):
            raise ValueError('ANYSOLVERS_ENGINE_ROOT does not contain an AnySolvers checkout')
        if args[:2] not in (['run', 'init'], ['run', 'resume'], ['method', 'which']):
            return source, None, project, bound_run
        pin = versions.pin_version(source)
    else:
        pin = versions.default_version(source or cwd)
    return versions.resolve_version(pin), pin, project, bound_run


def main():
    args = sys.argv[1:]
    cwd = Path.cwd().resolve()
    source = _source(cwd)
    try:
        if args[:1] == ['method'] and args[1:2] != ['which']:
            return versions.main(args[1:], prog='anysolv method', source=source or cwd)
        inspect = args[:2] == ['method', 'which']
        if inspect:
            parser = argparse.ArgumentParser(prog='anysolv method which', description='Show the method selected for this invocation')
            parser.add_argument('--run', help='Inspect a numbered batch')
            params = parser.parse_args(args[2:])
            if params.run and not BATCH.fullmatch(params.run):
                parser.error('expected a numbered batch such as demo/001')
        root, pin, project, bound_run = _selection(args, source, cwd)
        if inspect:
            run = params.run or bound_run
            result = {**(pin or {'commit': None, 'ref': None}), 'engine_root': str(root),
                      'project_root': str(project)}
            if run and BATCH.fullmatch(run):
                if not (project / 'runs' / run / 'state.json').is_file():
                    raise ValueError('batch has not been initialized: ' + run)
                result.update(run=run, batch_pinned=_batch_pin(project, run) is not None)
            print(json.dumps(result, ensure_ascii=False))
            return
        if pin:
            os.environ['ANYSOLVERS_METHOD_COMMIT'] = pin['commit']
            if pin.get('ref'):
                os.environ['ANYSOLVERS_METHOD_REF'] = pin['ref']
            else:
                os.environ.pop('ANYSOLVERS_METHOD_REF', None)
        os.environ['ANYSOLVERS_ENGINE_ROOT'] = str(root)
        os.environ['ANYSOLVERS_PROJECT_ROOT'] = str(project)
        if bound_run:
            os.environ.setdefault('ANYSOLVERS_RUN', bound_run)
            work = project / 'runs' / bound_run / 'research/drafts'
            if BATCH.fullmatch(bound_run) and cwd.is_relative_to(work) and cwd != work:
                actor_session = cwd.relative_to(work).parts[0]
                if os.environ.setdefault('ANYSOLVERS_SESSION', actor_session) != actor_session:
                    raise ValueError('working directory differs from the bound researcher session')
        roots = (source, Path(__file__).resolve().parent)
        python = next((str(root / '.venv/bin/python') for root in roots
                       if root and (root / '.venv/bin/python').is_file()), sys.executable)
        entry = versions.engine_cli(root)
        if entry is None:
            raise ValueError('method checkout has no CLI entry point: ' + str(root))
        os.execv(python, [python, '-B', str(entry), *args])
    except versions.MethodSourceRequired as exc:
        if args in (['--help'], ['-h']):
            print(f'usage: anysolv COMMAND ...\n\n{exc}')
            return
        sys.exit('anysolv: ' + str(exc))
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit('anysolv: ' + str(exc))


if __name__ == '__main__':
    main()
