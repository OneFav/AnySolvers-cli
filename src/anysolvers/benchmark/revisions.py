"""Immutable compact benchmark inputs and classification of scorer revisions."""
import ast
from pathlib import Path
import shutil
import tempfile

from anysolvers.benchmark import compact, layout
from anysolvers.core import common as c


def snapshot_path(run, reference, *, package_name=None):
    origin = c.ROOT if reference['path'] == '.' else c.contained(c.ROOT, reference['path'])
    return c.contained(run.parent, Path('.benchmarks') / reference['sha'] / (package_name or origin.name))


def freeze(run, origin, working, replacement=None, *, package_name=None):
    """Copy hashed files atomically. Never link mutable working files into a sealed revision."""
    hashes = dict(working)
    evaluator = 'env/evaluate.py'
    if replacement is not None:
        hashes[evaluator] = c.sha(replacement)
    reference = layout.reference(origin, hashes)
    target = snapshot_path(run, reference, package_name=package_name)
    if not target.exists():
        store = target.parent.parent
        store.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.revision-', dir=store) as stage:
            package = Path(stage) / target.name
            for name in hashes:
                path = package / name
                path.parent.mkdir(parents=True, exist_ok=True)
                src = replacement if name == evaluator and replacement is not None else c.contained(origin, name)
                shutil.copy(src, path)
            if layout.files(package) != hashes:
                raise ValueError('benchmark changed during snapshot creation; retry')
            # Rename the complete package. A failure before publishing it leaves no partial revision.
            target.parent.mkdir(exist_ok=True)
            package.rename(target)
            c.sync_directory(target.parent)
    if layout.files(target) != hashes:
        raise ValueError('frozen benchmark revision is damaged: ' + str(target))
    return target, reference


def load_frozen(run, state, reference):
    # A project-root benchmark keeps its original name if the whole project is moved.
    name = Path(state['benchmark_snapshot']).name if reference['path'] == '.' else None
    root = snapshot_path(run, reference, package_name=name)
    if str(root.relative_to(c.ROOT)) != state['benchmark_snapshot']:
        raise ValueError('unexpected benchmark snapshot path')
    manifest = compact.load(root)
    if manifest['compact_reference']['sha'] != reference['sha']:
        raise ValueError('frozen benchmark revision changed')
    return root, manifest


def _python_tree(path, *, ignore_messages=False):
    tree = ast.parse(path.read_bytes(), filename=str(path))
    if ignore_messages:
        for node in ast.walk(tree):
            if (isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                    and ast.get_docstring(node, clean=False) is not None):
                node.body.pop(0)
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
                args = node.exc.args
                if (isinstance(node.exc.func, ast.Name) and node.exc.func.id in ('ValueError', 'TypeError')
                        and not node.exc.keywords and len(args) == 1 and isinstance(args[0], ast.Constant)
                        and isinstance(args[0].value, str)):
                    args[0].value = ''
    return ast.dump(tree, include_attributes=False)


def classify(previous, current, mode):
    before = layout.files(previous)
    after = layout.files(current)
    changed = sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
    if any(not name.startswith('env/') for name in changed):
        raise ValueError('non-scorer benchmark inputs changed; use a new benchmark and batch')
    python = [n for n in changed if n.endswith('.py') and n in before and n in after]
    docs = [n for n in changed if Path(n).suffix.lower() in ('.md', '.rst')]
    same_ast = len(python) == len(changed) and all(
        _python_tree(previous / n) == _python_tree(current / n) for n in python)
    messages_only = len(python) + len(docs) == len(changed) and all(
        _python_tree(previous / n, ignore_messages=True) == _python_tree(current / n, ignore_messages=True)
        for n in python)
    if mode != 'auto':
        level, reason = mode, 'explicit override'
    elif same_ast:
        level, reason = 'minor', 'Python syntax trees unchanged'
    elif messages_only:
        level, reason = 'minor', 'only documentation or exception messages changed'
    else:
        level, reason = 'major', 'scoring implementation or environment assets changed'
    return dict(classification=level, mode=mode, reason=reason, files=changed, requires_rescoring=not same_ast)
