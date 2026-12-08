"""The files that make up a compact benchmark. Never import user-supplied code."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

from anysolvers.core import common as c


REQUIRED = ('task.md', 'data/dev.jsonl', 'know/baseline.py', 'env/evaluate.py')
FOLDERS = ('data', 'know', 'env')
INDEX = 'benchmark.yaml'


def create(name):
    root = c.contained(c.ROOT, Path('benchmarks') / c.identifier(name))
    root.parent.mkdir(parents=True, exist_ok=True)
    with c.directory_lock(root.parent):
        if root.exists():
            raise ValueError('benchmark directory already exists: ' + str(root.relative_to(c.ROOT)))
        with TemporaryDirectory(dir=root.parent, prefix='.benchmark-') as staging:
            package = Path(staging) / name
            package.mkdir()
            for directory in FOLDERS:
                (package / directory).mkdir()
            package.rename(root)
            c.sync_directory(root.parent)
    return {'benchmark': str(root.relative_to(c.ROOT)), 'required': list(REQUIRED)}


def project_relative(reference):
    """Strip the project root or an alias of it, preserving the suffix for containment checks."""
    path = Path(reference)
    if not path.is_absolute():
        return path
    if path.is_relative_to(c.ROOT):
        return path.relative_to(c.ROOT)
    for prefix in (*reversed(path.parents), path):
        if prefix.resolve() == c.ROOT:
            return path.relative_to(prefix)
    return path


def package_root(reference):
    """Resolve a project package by short name, directory, or explicit legacy index."""
    path = project_relative(reference)
    if not path.parts:
        return c.ROOT
    target = c.contained(c.ROOT, path)
    if path.name == INDEX:
        if not target.is_file():
            raise ValueError('missing benchmark index: ' + str(path))
        return target.parent
    if len(path.parts) == 1 and not target.is_dir():
        return c.contained(c.ROOT, Path('benchmarks') / c.identifier(path.name))
    return target


def _digest(path, require_content):
    checksum = hashlib.sha256()
    has_content = False
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(chunk)
            if require_content and not has_content:
                has_content = bool(chunk.strip())
    return checksum.hexdigest(), has_content


def _assets(directory):
    for path in sorted(directory.iterdir()):
        if path.name in ('__pycache__', '.pytest_cache', '.DS_Store') or path.suffix in ('.pyc', '.pyo'):
            continue
        if path.is_symlink():
            raise ValueError('symlink in benchmark: ' + str(path))
        if path.is_dir():
            yield from _assets(path)
        elif path.is_file():
            yield path
        else:
            raise ValueError('benchmark asset must be a regular file: ' + str(path))


def files(root):
    """Return the hashes of the package assets after checking its required layout."""
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('expected a benchmark directory: ' + str(root))
    hashes = {}
    missing = []
    empty = []
    for name in REQUIRED:
        path = c.contained(root, name)
        if not path.is_file():
            missing.append(name)
            continue
        hashes[name], content = _digest(path, True)
        if not content:
            empty.append(name)
    problems = [label + ', '.join(names) for label, names in (
        ('missing required files: ', missing), ('empty required files: ', empty)) if names]
    if problems:
        raise ValueError('; '.join(problems))
    for directory in FOLDERS:
        for path in _assets(root / directory):
            name = path.relative_to(root).as_posix()
            if name not in hashes:
                hashes[name], _ = _digest(path, False)
    return hashes


def splits(paths):
    """Map top-level JSONL filenames to the established dataset purposes."""
    return {path.stem: {'dev': 'anchor', 'final': 'final'}.get(path.stem, 'challenge')
            for path in map(Path, paths) if path.parent == Path('data') and path.suffix == '.jsonl'}


def reference(root, hashes):
    root = Path(root)
    location = root.relative_to(c.ROOT) if root.is_relative_to(c.ROOT) else root
    return {'path': str(location), 'sha': c.digest(hashes)}


def check(root):
    hashes = files(root)
    return {'ok': True, 'benchmark': reference(root, hashes),
            'required': list(REQUIRED), 'datasets': splits(hashes)}
