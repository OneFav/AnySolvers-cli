"""Capture a command's working directory as a reproducible candidate."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import stat
import tempfile

from anysolvers.core import common as c
from anysolvers.core.ledger import validate_descriptor


def workspace(run, sid, argv, shorthand, *, replay=False):
    """Preserve argv/cwd in the draft; accept a path to a draft script from outside."""
    draft = c.contained(run, Path('research/drafts') / sid)
    if not draft.is_dir():
        raise ValueError('researcher work directory is missing: ' + str(draft))
    cwd = Path.cwd()
    root = cwd if cwd.is_relative_to(draft) else draft
    argv = list(argv)
    script_index = None
    if shorthand and argv[0].endswith('.py'):
        argv.insert(0, 'python')
        script_index = 1
    elif argv[0] in ('python', 'python3') and len(argv) > 1 and not argv[1].startswith('-'):
        script_index = 1
    elif '/' in argv[0]:
        script_index = 0

    if script_index is not None:
        argument = Path(argv[script_index])
        specified = Path(os.path.abspath(cwd / argument))
        if not cwd.is_relative_to(draft) and specified.is_relative_to(draft):
            local = c.contained(draft, specified.relative_to(draft))
            root = local.parent
            argv[script_index] = ('./' if script_index == 0 else '') + local.name
        elif argument.is_absolute() and argument.is_relative_to(root):
            local = c.contained(root, argument.relative_to(root))
            argv[script_index] = ('./' if script_index == 0 else '') + local.relative_to(root).as_posix()
        elif script_index == 1 or not argument.is_absolute():
            local = c.contained(root, argument)
        else:
            local = None  # Absolute executables are supplied by the task environment.
        if local is not None and not replay and not local.is_file():
            raise ValueError('program file missing in the researcher working directory: ' + str(local))
    return root, argv


def _copy_file(origin, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(origin, flags), 'rb') as reader, target.open('xb') as writer:
        mode = os.fstat(reader.fileno()).st_mode
        if not stat.S_ISREG(mode):
            raise ValueError('expected a regular program file: ' + str(origin))
        while block := reader.read(1024 * 1024):
            digest.update(block)
            writer.write(block)
        executable = bool(mode & 0o111)
        os.fchmod(writer.fileno(), 0o755 if executable else 0o644)
        writer.flush()
        os.fsync(writer.fileno())
    return dict(sha=digest.hexdigest(), executable=executable)


def _raise(error):
    raise error


@contextmanager
def capture(run, sid, argv, shorthand):
    root, argv = workspace(run, sid, argv, shorthand)
    candidates = c.contained(run, 'research/candidates')
    candidates.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.anysolv-eva-', dir=candidates) as temporary:
        package = Path(temporary) / 'bundle'
        files = package / 'files'
        files.mkdir(parents=True)
        inventory = {}
        for directory, dirs, names in os.walk(root, onerror=_raise):
            directory = Path(directory)
            dirs[:] = sorted(name for name in dirs if name not in {'.git', '__pycache__', '.venv'})
            for name in dirs:
                if (directory / name).is_symlink():
                    raise ValueError('symlink in program directory: ' + str(directory / name))
            for name in sorted(names):
                if name == '.DS_Store' or name.endswith('.pyc'):
                    continue
                origin = directory / name
                relative = origin.relative_to(root).as_posix()
                if origin.is_symlink() or not origin.is_file():
                    raise ValueError('expected a regular program file: ' + relative)
                inventory[relative] = _copy_file(origin, files / relative)
        for directory, _, _ in os.walk(files, topdown=False, onerror=_raise):
            c.sync_directory(directory)
        descriptor = dict(schema_version=1, argv=argv, files=inventory)
        validate_descriptor(descriptor)
        c.write_json(package / 'program.json', descriptor)
        yield package, descriptor


def install(run, cfg, state, records, sid, request_id, parent, bundle):
    from anysolvers.research.runtime import validate_candidate

    package, descriptor = bundle
    prefix = 'research/candidates/' + request_id
    target = c.contained(run, prefix)
    relative = prefix + '/manifest.json'
    manifest = dict(schema_version=2, candidate_id=request_id, task_id=cfg['task']['task_id'],
                    source_file=prefix + '/program.json', entrypoint='command', dependencies=[],
                    parent_id=parent, rationale='Measured with anysolv eva', session_id=sid)
    if target.exists():
        sealed = c.read_json(c.contained(run, manifest['source_file']))
        registered = request_id in state['deliveries']['candidate']
        if (c.read_json(c.contained(run, relative)) != manifest or sealed['argv'] != descriptor['argv']
                or (not registered and sealed != descriptor)):
            raise ValueError('candidate ID already belongs to a different program')
    else:
        validate_candidate(cfg, state, manifest, records)
        c.write_json(package / 'manifest.json', manifest)
        package.rename(target)
        c.sync_directory(target.parent)
    return relative
