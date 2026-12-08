"""Descriptor-based extension loading and working-file identities for older batches."""
import importlib.util
from importlib import import_module
from pathlib import Path

import yaml

from anysolvers.core import builtins, common as c


def legacy_selector(use):
    parts = Path(use).parts
    if len(parts) < 3 or parts[0] != 'modules':
        return None
    _, kind, directory, *tail = parts
    name = directory.replace('_', '-')
    if kind == 'datasets' and name == 'stratified-holdout' and tail == ['feedback-challenges.yaml']:
        return 'feedback-challenges'
    if (name in builtins.METHODS and kind == builtins.METHODS[name]['kind']
            and tail in ([], ['method.yaml'], ['MODULE.md'], ['schemas', kind + '.json'])):
        return name
    return None


def working_pins(modules):
    framework = c.ENGINE_ROOT / 'src/anysolvers'
    files = [framework/'core/schemas.json', framework/'legacy/schemas.json', framework/'commands.json']
    bound = {entry['path'] for entry in modules.values()}
    for entry in modules.values():
        bound.update(entry['resources'])
    files.extend(path for path in sorted(framework.rglob('*.py'))
                 if path.name != 'archive.py' and
                 (path.parent == framework/'core' or c.logical_path(path) not in bound))
    return {c.logical_path(path): c.file_ref(path) for path in files}


def entry_path(use):
    if use in builtins.METHODS:
        return c.workspace_file(builtins.source(use))
    path = c.workspace_file(use)
    parts = Path(use).parts
    # An absent directory can still refer to a previously bundled implementation.
    is_package = len(parts) == 3 and parts[0] == 'modules' and (path.is_dir() or not path.suffix)
    if is_package or (path.name in ('method.yaml', 'MODULE.md') and not path.exists()):
        package = path if is_package else path.parent
        candidates = (package / 'method.yaml', package / 'MODULE.md',
                      package / 'schemas' / (package.parent.name + '.json'))
        path = next((item for item in candidates if item.is_file()), candidates[0])
    parts = path.relative_to(c.ENGINE_ROOT).parts
    descriptor = len(parts) == 4 and (path.suffix == '.yaml' or path.name == 'MODULE.md')
    contract = len(parts) == 5 and parts[3:] == ('schemas', parts[1] + '.json')
    if not (descriptor or contract) or parts[0] != 'modules':
        raise ValueError('expected a method descriptor or output schema under modules/<kind>/<method>/')
    return c.workspace_file(str(path.relative_to(c.ENGINE_ROOT)))


def dependency(entry, relative):
    main = entry_path(entry['path'])
    package = main.parents[1] if main.suffix == '.json' else main.parent
    if package.parent.name != entry['kind']:
        raise ValueError('module kind must match modules/<kind>/<method>/')
    if Path(relative).is_absolute():
        raise ValueError('module dependency must be relative')
    # Check symlinks before normalizing '..', then enforce the owning module boundary.
    current = package
    for part in Path(relative).parts:
        current = current / part
        if current.is_symlink():
            raise ValueError('symlink in module dependency')
    path = current.resolve()
    if not path.is_relative_to(package):
        raise ValueError('module dependency escapes its package')
    return c.workspace_file(str(path.relative_to(c.ENGINE_ROOT)))


def descriptor(path):
    if path.suffix == '.json':
        # A data-only step needs just its output schema. A package with executable
        # hooks supplies a descriptor so its handlers and dependencies can be pinned.
        _, kind, package, _, filename = path.relative_to(c.ENGINE_ROOT).parts
        meta = dict(id=package.replace('_', '-'), version='1.0.0', kind=kind,
                    accepts=[], produces=[kind], execution={'mode': 'main', 'delegates': {}},
                    contracts={kind: 'schemas/' + filename}, handlers={}, files=[], defaults={}, capabilities={})
    elif path.suffix == '.yaml':
        meta = c.read_yaml(path)
    else:
        pieces = path.read_text().split('---', 2)
        if len(pieces) != 3 or pieces[0].strip():
            raise ValueError('legacy module needs YAML frontmatter')
        meta = yaml.load(pieces[1], Loader=c.StrictLoader)
    return meta


def invoke(path, operation, builtin, *args, **kwargs):
    if builtin:
        module_name = '.'.join(path.relative_to(c.ENGINE_ROOT / 'src').with_suffix('').parts)
        # Embedded readers can point at another working copy. Its handler must
        # match the installed implementation before it can execute.
        imported = Path(importlib.util.find_spec(module_name).origin).resolve()
        if imported != path and c.sha(imported) != c.sha(path):
            raise ValueError('loaded handler differs from selected method checkout: ' + module_name)
        module = import_module(module_name)
    else:
        spec = importlib.util.spec_from_file_location('anysolvers_module_' + c.sha(path), path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return getattr(module, operation)(*args, **kwargs)
