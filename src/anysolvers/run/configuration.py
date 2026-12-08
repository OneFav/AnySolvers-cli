"""Resolve a batch's research settings, including older inherited configurations."""
import copy

from anysolvers.core import builtins, common as c
from anysolvers.legacy.inherited import read_base


def merge(base, overrides):
    result = copy.deepcopy(base)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def normalize(base, default_methods=None):
    c.validate('research_settings' if base.get('schema_version') == 9 else 'config_template', base)
    result = copy.deepcopy(base)
    result['schema_version'] = 5  # Effective method configuration version.
    if default_methods is None:
        default_methods = {slot: {'use': name} for slot, name in builtins.DEFAULTS.items()}
    result['modules'] = merge(default_methods, result.get('modules', {}))
    if 'dataset_strategy' in result:
        strategy = result['dataset_strategy']
        explicit = base.get('modules', {}).get('datasets', {}).get('use', strategy)
        if explicit != strategy:
            raise ValueError('dataset_strategy conflicts with modules.datasets.use')
        result['modules']['datasets']['use'] = strategy
    if 'trace_retention' in result['compute']:
        retention = result['compute']['trace_retention']
        explicit = base.get('modules', {}).get('evaluation', {}).get('params', {})
        if explicit.get('trace_retention', retention) != retention:
            raise ValueError('conflicting trace_retention settings in compute and evaluation parameters')
        result['modules']['evaluation'].setdefault('params', {})['trace_retention'] = retention
    c.validate('method_bindings', result['modules'])
    if 'researchers' in result:
        roster = result['researchers']
        for actor, member in roster.items():
            if member['model'].casefold() in ('inherit', 'auto', 'default'):
                raise ValueError('researcher must specify an explicit model: ' + actor)
            c.identifier(f"{actor}-r{member['rounds']:03d}")
        result['budgets'].update(researchers=len(roster),
                                 rounds_per_researcher=max(m['rounds'] for m in roster.values()),
                                 session_wall_s=max(m['session_wall_s'] for m in roster.values()))
        # Module-level launch inspection still resolves the default research delegate.
        # A named session uses its actor's entry, including its own model and limits.
        default_member = roster[min(roster)]
        agent = result.setdefault('agent', dict(backend='current-conversation',
                                                native_subagents=True, profiles={}))
        agent['profiles'].setdefault('research', {k: default_member[k] for k in ('model', 'reasoning_effort')})
    agent = result['agent']
    defaults = agent.pop('defaults', {})
    agent['profiles'] = {name: merge(defaults, values)
                         for name, values in agent['profiles'].items()}
    c.validate('agent', agent)
    return result


def overlay(document, base=None, default_methods=None):
    if document.get('schema_version') != 9:
        from anysolvers.legacy.inherited import overlay as inherited_overlay
        return inherited_overlay(document, base, default_methods)
    c.validate('benchmark_run_document', document)
    return normalize(document, default_methods)


def prepare(config_path):
    """Read a base or a not-yet-initialized run draft. No task reads or asset writes."""
    path = c.workspace_file(config_path)
    raw = c.read_yaml(path)
    if raw.get('schema_version') in (8, 9):
        if path.name == 'run.yaml' and (path.parent/'state.json').exists():
            raise ValueError('initialized run requires --run so its frozen base version is used')
        if raw['schema_version'] == 9:
            return normalize(raw)
        c.validate('run_document', raw)
        return overlay(raw, read_base(raw['extends']))
    return normalize(read_base(config_path))


def effective(document, lock):
    # Fill omitted slots from this batch's recorded choices. Editing the defaults
    # in a later checkout only affects new batches or an explicit resume.
    from anysolvers.core.module_runtime import binding_for, selector
    default_methods = {slot: {'use': binding_for(entry), 'params': entry['params']}
                       for slot, entry in lock['modules'].items()}
    if document['schema_version'] == 9:
        if document.get('benchmark') != lock['benchmark']['path']:
            raise ValueError('benchmark reference changed')
        cfg = overlay(document, default_methods=default_methods)
        cfg['benchmark'] = copy.deepcopy(lock['benchmark'])
    else:
        from anysolvers.legacy.inherited import settings
        cfg = settings(document, lock, default_methods)
    if set(cfg['modules']) != set(lock['modules']):
        raise ValueError('module slots differ from frozen bindings')
    for slot, binding in cfg['modules'].items():
        frozen = lock['modules'][slot]
        if selector(binding['use']) != selector(binding_for(frozen)):
            raise ValueError('module reference differs from frozen binding: ' + slot)
        if merge(frozen['defaults'], binding.get('params',{})) != frozen['params']:
            raise ValueError('module parameters differ from frozen binding: ' + slot)
    cfg.update({key: copy.deepcopy(lock[key])
                for key in ('task', 'modules', '_pins', 'run_id', 'created_at')})
    if 'method_commit' in lock:
        cfg['method_commit'] = lock['method_commit']
    if 'implementation_sha' in lock:
        cfg['implementation_sha'] = lock['implementation_sha']
        if cfg['implementation_sha'] != c.implementation_digest(cfg):
            raise ValueError('implementation identity differs from frozen bindings')
    c.validate('config', cfg)
    return cfg
