"""Resolve built-in operations and explicitly configured method extensions."""
from copy import deepcopy
from pathlib import Path

from anysolvers.core import builtins, common as c
from anysolvers.legacy import extensions


def selector(use):
    """Canonical identity for a built-in name or an explicitly configured extension."""
    if use in builtins.METHODS:
        return use
    path = extensions.entry_path(use)
    legacy = extensions.legacy_selector(use)
    if legacy and not path.exists():
        return legacy
    if not path.is_file():
        raise ValueError('method descriptor or output schema missing: ' + str(use))
    return str(path.relative_to(c.ENGINE_ROOT))


def binding_for(entry):
    name = entry['id']
    if name in builtins.METHODS and entry['path'] == builtins.source(name):
        return name
    return entry['path']


def dependency(entry, relative):
    """A method owns its complete package; dependencies cannot cross into another package."""
    name = binding_for(entry)
    if name in builtins.METHODS:
        owner = Path(builtins.METHODS[name]['source']).parts[0]
        return c.contained(c.ENGINE_ROOT / 'src/anysolvers' / owner, relative)
    return extensions.dependency(entry, relative)


def read_module(use, params=None, *, contracts_only=False):
    from anysolvers.run.configuration import merge
    use = selector(use)
    builtin = use in builtins.METHODS
    if builtin:
        path = c.workspace_file(builtins.source(use))
        meta = deepcopy(builtins.metadata(use))
    else:
        path = extensions.entry_path(use)
        meta = extensions.descriptor(path)
    if not isinstance(meta, dict):
        raise ValueError('expected a method descriptor mapping')
    c.validate('module', meta)
    entry = dict(meta, **c.file_ref(path))
    entry['resources'] = {}
    relatives = list(meta['contracts'].values())
    if not (builtin and contracts_only):
        relatives.extend([*meta['handlers'].values(), *meta['files']])
    if meta.get('parameters'):
        relatives.append(meta['parameters'])
    for relative in dict.fromkeys(relatives):
        file = dependency(entry, relative)
        entry['resources'][str(file.relative_to(c.ENGINE_ROOT))] = c.file_ref(file)
    if builtin and not contracts_only:
        shared = ['src/anysolvers/core/builtins.py']
        if use == 'notebook-collaboration':
            shared.append('.agents/skills/anysolvers-run/references/researcher.md')
        for name in shared:
            entry['resources'][name] = c.file_ref(c.workspace_file(name))
    entry['params'] = merge(meta['defaults'], params or {})
    if meta.get('parameters'):
        c.validate_schema(c.read_json(dependency(entry, meta['parameters'])), entry['params'])
    elif entry['params']:
        raise ValueError('module has no parameter schema: ' + meta['id'])
    c.validate('module_ref', entry)
    return entry


def resolve_bindings(bindings, *, git_backed=False):
    result = {slot:read_module(binding['use'], binding.get('params'), contracts_only=git_backed)
              for slot,binding in bindings.items()}
    for slot,entry in result.items():
        if entry['kind'] != slot:
            raise ValueError('module kind does not match slot: ' + slot)
    return result


def verify(entry):
    c.read_pinned(entry, 'module file')
    for ref in entry['resources'].values():
        c.read_pinned(ref, 'module dependency')


def output_schema(entry, kind):
    if kind not in entry['contracts']:
        raise ValueError('module does not declare output contract: ' + kind)
    path = dependency(entry, entry['contracts'][kind])
    ref = entry['resources'][str(path.relative_to(c.ENGINE_ROOT))]
    # Sealed studies retain the original path and SHA. A relocated built-in
    # contract can satisfy that reference only with identical bytes.
    retired = extensions.legacy_selector(entry['path'])
    if not path.exists() and retired == entry['id'] and retired in builtins.METHODS:
        target = builtins.metadata(retired)['contracts'].get(kind)
        if target:
            owner = Path(builtins.source(retired)).parts[:3]
            ref = dict(ref, path=str(Path(*owner) / target))
    return c.parse_json(c.read_pinned(ref, 'module contract').decode())


def compatible(old, new):
    if old['kind'] != new['kind'] or set(old['produces']) != set(new['produces']):
        raise ValueError('incompatible output contract or module kind')
    if not set(old['handlers']).issubset(new['handlers']):
        raise ValueError('replacement is missing a required module operation')
    # Compare recorded schema hashes, so an edited old package need not be loaded to bind.
    for kind in old['contracts']:
        if kind not in new['contracts']:
            raise ValueError('incompatible output contract: ' + kind)
        a = str(dependency(old, old['contracts'][kind]).relative_to(c.ENGINE_ROOT))
        b = str(dependency(new, new['contracts'][kind]).relative_to(c.ENGINE_ROOT))
        if old['resources'][a]['sha'] != new['resources'][b]['sha']:
            raise ValueError('incompatible output contract version: ' + kind)


def invoke(cfg, slot, operation, *args, **kwargs):
    """Call the selected checkout's implementation or dispatch an older binding."""
    entry = cfg['modules'][slot]
    builtin = binding_for(entry) in builtins.METHODS
    if callable(operation):
        if builtin and 'method_commit' in cfg:
            handler = entry['handlers'].get(operation.__name__)
            if handler:
                source = Path(entry['path']).parent.joinpath(handler).relative_to('src').with_suffix('')
                if operation.__module__ == '.'.join(source.parts):
                    return operation(*args, **kwargs)
        operation = operation.__name__
    verify(entry)
    if operation not in entry['handlers']:
        raise ValueError('module has no handler: ' + slot + '/' + operation)
    path = dependency(entry, entry['handlers'][operation])
    return extensions.invoke(path, operation, builtin, *args, **kwargs)
