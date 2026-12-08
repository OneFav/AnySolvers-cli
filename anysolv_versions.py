"""Local Git store for immutable method revisions and editable method drafts."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


NAME = re.compile(r'[a-z][a-z0-9]*(?:-[a-z0-9]+)*')
COMMIT = re.compile(r'[0-9a-f]{40}')
TAG = 'refs/tags/method/'
# The engine and its example configuration are the version boundary. Runs,
# benchmarks, project knowledge, environments and user files outside it stay local.
ENGINE_PATHS = ('.agents/skills', 'src/anysolvers', 'modules', 'tools', 'examples', 'configs', 'docs', 'tests/fixtures',
                'README.md', 'AGENTS.md', 'anysolv.py', 'anysolv_versions.py',
                'pyproject.toml', '.gitignore')


class MethodSourceRequired(ValueError):
    def __init__(self):
        super().__init__('From the AnySolvers source checkout, run "anysolv method default" '
                         'to initialize the method store. Then run "anysolv --help" from any directory.')


def method_home():
    configured = os.environ.get('ANYSOLVERS_METHOD_HOME')
    path = Path(configured).expanduser() if configured else Path.home() / '.local/share/anysolvers/methods'
    if not path.is_absolute():
        raise ValueError('ANYSOLVERS_METHOD_HOME must be an absolute directory')
    return path.resolve()


def engine_cli(root):
    """Locate the selected revision's entry point, including previously published revisions."""
    root = Path(root)
    for entry, schema in (('src/anysolvers/cli.py', 'src/anysolvers/core/schemas.json'),
                          ('tools/cli.py', 'tools/schemas.json')):
        if (root / entry).is_file() and (root / schema).is_file():
            return root / entry
    return None


def is_method_source(root):
    root = Path(root)
    return (root / '.git').exists() and engine_cli(root) is not None


def _git(*args, data=None, extra_env=None):
    # Isolate index, hooks, filters, signing and author settings from the caller.
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0',
               GIT_AUTHOR_NAME='AnySolvers', GIT_AUTHOR_EMAIL='local@anysolvers.invalid',
               GIT_COMMITTER_NAME='AnySolvers', GIT_COMMITTER_EMAIL='local@anysolvers.invalid')
    env.update(extra_env or {})
    cmd = ['git', '-c', 'core.hooksPath=' + os.devnull, '-c', 'core.fsmonitor=false',
           '-c', 'core.autocrlf=false', '-c', 'core.precomposeunicode=false',
           '-c', 'core.quotePath=false', *map(str, args)]
    result = subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors='replace').strip() or 'Git method operation failed')
    return result.stdout


@contextmanager
def _store():
    home = method_home()
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (home / '.lock').open('a+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        db = home / 'objects.git'
        if not (db / 'HEAD').exists():
            _git('init', '--bare', '--object-format=sha1', '--template=', db)
        yield home, db


@contextmanager
def _read_store():
    """A pinned agent may have read-only access to the published store."""
    home = method_home()
    try:
        lock = (home / '.lock').open('rb')
    except FileNotFoundError:
        yield home, None
        return
    with lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        db = home / 'objects.git'
        yield home, db if (db / 'HEAD').is_file() else None


def _repo(db, *args, **kwargs):
    return _git('--git-dir', db, *args, **kwargs).decode().strip()


def _tree(db, source):
    """Read current framework bytes through a temporary index, never the user's index."""
    source = Path(source).resolve()
    if engine_cli(source) is None:
        raise ValueError('method source does not contain an AnySolvers engine: ' + str(source))
    paths = [path for path in ENGINE_PATHS if (source / path).exists()]
    if is_method_source(source):
        # Honor local ignores (including untracked secrets) and omit project directories.
        listing = _git('-C', source, 'ls-files', '-co', '--exclude-standard', '-z', '--', *paths)
        names = [os.fsdecode(p) for p in listing.split(b'\0') if p]
    else:
        names = []
        for name in paths:
            root = source / name
            if root.is_dir():
                for directory, dirs, files in os.walk(root):
                    dirs[:] = [d for d in dirs if not d.startswith('.') and d != '__pycache__']
                    names.extend(str((Path(directory) / f).relative_to(source)) for f in files)
            else:
                names.append(name)
    keep = []
    for name in names:
        path = source / name
        if (path.name.startswith('.') and name != '.gitignore' or '__pycache__' in path.parts
                or path.suffix in ('.pyc', '.pyo', '.pem', '.key') or not path.exists()):
            continue
        if path.is_symlink() or not path.resolve().is_relative_to(source):
            raise ValueError('method files must be contained regular files: ' + name)
        if path.is_file():
            keep.append(os.fsencode(name))
    if not keep:
        raise ValueError('method snapshot contains no framework files')
    with tempfile.TemporaryDirectory(dir=db.parent) as tmp:
        opts = dict(extra_env={'GIT_INDEX_FILE': str(Path(tmp) / 'index'), 'GIT_LITERAL_PATHSPECS': '1'})
        args = ('-C', source, '--git-dir', db, '--work-tree', source)
        _git(*args, 'add', '--force', '--pathspec-from-file=-', '--pathspec-file-nul',
             data=b'\0'.join(keep) + b'\0', **opts)
        return _git(*args, 'write-tree', **opts).decode().strip()


def _commit(db, tree, *, parent=None):
    args = ['commit-tree', tree]
    if parent:
        args.extend(['-p', parent])
    # Identical tree + parent gives a stable revision independently of clock/host.
    env = {'GIT_AUTHOR_DATE': '2000-01-01T00:00:00Z', 'GIT_COMMITTER_DATE': '2000-01-01T00:00:00Z'}
    return _repo(db, *args, data=b'AnySolvers method snapshot\n', extra_env=env)


def _tags(db):
    rows = _repo(db, 'for-each-ref', '--format=%(refname) %(objectname)', TAG)
    return {ref[len(TAG):]: sha for ref, sha in (row.split() for row in rows.splitlines())}


def _pin(db, commit):
    names = sorted(name for name, value in _tags(db).items() if value == commit)
    return dict(ref=names[0] if names else None, commit=commit)


def _snapshot(db, source):
    tree = _tree(db, source)
    commit = _commit(db, tree)
    _repo(db, 'update-ref', 'refs/anysolv/snapshots/' + commit, commit)
    return commit


def _default(home, db, source, snapshot=None):
    pointer = home / 'default'
    tags = _tags(db)
    if pointer.exists():
        ref = pointer.read_text().strip()
        if ref not in tags:
            raise ValueError('method store default refers to an unavailable version: ' + ref)
        return dict(ref=ref, commit=tags[ref])
    ref = 'default/v1'
    if ref not in tags:
        if snapshot is None and engine_cli(source) is None:
            raise MethodSourceRequired()
        commit = snapshot or _snapshot(db, source)
        _repo(db, 'update-ref', TAG + ref, commit, '0' * 40)
    else:
        commit = tags[ref]
    _checkout(home, db, commit)
    _select(home, ref)
    return dict(ref=ref, commit=commit)


def _select(home, ref):
    tmp = home / '.default-next'
    with tmp.open('w') as stream:
        stream.write(ref + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, home / 'default')
    directory = os.open(home, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def default_version(source):
    with _read_store() as (home, db):
        if db is None and engine_cli(source) is None:
            raise MethodSourceRequired()
        if db is not None and (home / 'default').is_file():
            return _default(home, db, source)
    with _store() as (home, db):
        return _default(home, db, source)


def _verify_worktree(db, path, commit):
    gitdir = Path(_git('-C', path, 'rev-parse', '--path-format=absolute', '--git-common-dir').decode().strip())
    head = _git('-C', path, 'rev-parse', 'HEAD').decode().strip()
    if gitdir.resolve() != db.resolve() or head != commit:
        raise ValueError('incorrect method checkout for commit ' + commit)
    changes = _git('-C', path, 'status', '--porcelain=v1', '-z', '--untracked-files=all')
    if changes:
        raise ValueError('immutable method checkout was modified: ' + str(path))


def pin_version(source):
    source = Path(source).resolve()
    with _read_store() as (home, db):
        if db is not None and source.parent == home / 'versions' and COMMIT.fullmatch(source.name):
            _verify_worktree(db, source, source.name)
            return _pin(db, source.name)
    with _store() as (home, db):
        if source.parent == home / 'work':
            tree = _tree(db, source)
            parent = _repo(db, 'rev-parse', '--verify', 'refs/heads/work/' + source.name)
            if tree == _repo(db, 'rev-parse', parent + '^{tree}'):
                return _pin(db, parent)
            commit = _commit(db, tree, parent=parent)
            _repo(db, 'update-ref', 'refs/anysolv/snapshots/' + commit, commit)
        else:
            commit = _snapshot(db, source)
            if not (home / 'default').exists():
                _default(home, db, source, snapshot=commit)
        return _pin(db, commit)


def _checkout(home, db, commit):
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        raise ValueError('invalid method commit')
    if _repo(db, 'cat-file', '-t', commit) != 'commit':
        raise ValueError('method revision must refer to a commit')
    path = home / 'versions' / commit
    if not path.exists():
        path.parent.mkdir(exist_ok=True)
        _repo(db, 'worktree', 'add', '--detach', path, commit)
    _verify_worktree(db, path, commit)
    return path


def _verify_ref(db, pin):
    ref = pin.get('ref')
    if ref is not None and _tags(db).get(ref) != pin['commit']:
        raise ValueError('method tag and commit disagree: ' + str(ref))


def resolve_version(pin):
    commit = pin.get('commit')
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        raise ValueError('invalid method commit')
    with _read_store() as (home, db):
        path = home / 'versions' / commit
        if db is not None and path.is_dir():
            _verify_ref(db, pin)
            _verify_worktree(db, path, commit)
            return path
    with _store() as (home, db):
        _verify_ref(db, pin)
        return _checkout(home, db, commit)


def _version(tags, ref):
    if ref not in tags:
        raise ValueError('unknown method version: ' + ref)
    return dict(ref=ref, commit=tags[ref])


def _draft(home, name):
    if not NAME.fullmatch(name):
        raise ValueError('use a lowercase hyphenated method name')
    return home / 'work' / name


def _revision(home, db, tags, name):
    if name in tags:
        return tags[name]
    draft = _draft(home, name)
    if not draft.is_dir():
        raise ValueError('unknown method draft: ' + name)
    return _tree(db, draft)


def method_command(action, source, args):
    if action == 'default':
        default = default_version(source)
        if args.commit:
            return default['commit']
        return dict(default, directory=str(resolve_version(default)))
    if action == 'list':
        default_version(source)
        with _read_store() as (home, db):
            current = _default(home, db, source)
            work = home / 'work'
            drafts = sorted(p.name for p in work.iterdir() if p.is_dir()) if work.exists() else []
            return dict(default=current, versions=[dict(ref=k, commit=v) for k, v in _tags(db).items()], drafts=drafts)
    with _store() as (home, db):
        _default(home, db, source)
        tags = _tags(db)
        if action == 'use':
            pin = _version(tags, args.version)
            _checkout(home, db, pin['commit'])
            _select(home, pin['ref'])
            return pin
        if action == 'diff':
            left, right = (_revision(home, db, tags, name) for name in (args.left, args.right))
            return _git('--git-dir', db, 'diff', '--no-ext-diff', '--no-textconv', left, right, '--').decode(errors='replace')
        draft = _draft(home, args.name)
        branch = 'work/' + args.name
        if action == 'fork':
            pin = _version(tags, args.version)
            if draft.exists() or (args.name != args.version.split('/')[0] and
                                  any(ref.startswith(args.name + '/') for ref in tags)):
                raise ValueError('method name already exists: ' + args.name)
            draft.parent.mkdir(exist_ok=True)
            _repo(db, 'worktree', 'add', '-b', branch, draft, pin['commit'])
            return dict(name=args.name, directory=str(draft), base=pin)
        if not draft.is_dir():
            raise ValueError('unknown method draft: ' + args.name)
        parent = _repo(db, 'rev-parse', '--verify', 'refs/heads/' + branch)
        if _git('-C', draft, 'symbolic-ref', 'HEAD').decode().strip() != 'refs/heads/' + branch:
            raise ValueError('method draft is on a different branch')
        tree = _tree(db, draft)
        commit = parent if tree == _repo(db, 'rev-parse', parent + '^{tree}') else _commit(db, tree, parent=parent)
        versions = [int(ref.split('/v')[1]) for ref in tags if ref.startswith(args.name + '/')]
        ref = f'{args.name}/v{max(versions, default=0) + 1}'
        _checkout(home, db, commit)
        if versions and commit == tags[f'{args.name}/v{max(versions)}']:
            ref = f'{args.name}/v{max(versions)}'
        else:
            _repo(db, 'update-ref', '--stdin', data=(f'start\nupdate refs/heads/{branch} {commit} {parent}\n'
                                                     f'create {TAG}{ref} {commit}\nprepare\ncommit\n').encode())
        # Keep the saved draft's index in sync with its new HEAD; unrelated
        # staged paths and working files belong to the editor.
        _git('-C', draft, 'reset', '-q', commit, '--', *ENGINE_PATHS)
        return dict(ref=ref, commit=commit)


def main(argv=None, *, prog=None, source=None):
    parser = argparse.ArgumentParser(prog=prog or 'anysolv method', description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    which = actions.add_parser('which', help='Show the method this shell or batch uses')
    which.add_argument('--run', help='Read a numbered batch binding')
    actions.add_parser('list', help='List published versions and editable drafts')
    actions.add_parser('default').add_argument('--commit', action='store_true')
    actions.add_parser('use').add_argument('version')
    fork = actions.add_parser('fork')
    fork.add_argument('version')
    fork.add_argument('name')
    actions.add_parser('save').add_argument('name')
    diff = actions.add_parser('diff')
    diff.add_argument('left')
    diff.add_argument('right')
    args = parser.parse_args(argv)
    if args.action == 'which':
        parser.error('method which requires the anysolv launcher')
    try:
        value = method_command(args.action, source or Path(__file__).resolve().parent, args)
    except (OSError, ValueError) as exc:
        parser.exit(1, f'{parser.prog}: {exc}\n')
    if isinstance(value, str):
        print(value, end='' if args.action == 'diff' else '\n')
    else:
        print(json.dumps(value, ensure_ascii=False, separators=(',', ':')))
