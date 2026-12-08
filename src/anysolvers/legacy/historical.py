"""Inspect flat and numbered historical runs without invoking their retired methods."""
import copy

import yaml

from anysolvers.core import common as c


def read_only(document):
    return document.get('schema_version') in (2, 3, 4, 6, 7)


def _validate_config(cfg):
    """Read-only legacy evidence: check identity/digests, never execute old protocols."""
    if cfg.get('schema_version') not in (2,3):
        raise ValueError('unsupported historical configuration')
    c.identifier(cfg['run_id'])
    for key in ('task','compute','agent','budgets','final','plugins','_pins'):
        if not isinstance(cfg.get(key),dict):
            raise ValueError('invalid historical configuration field: '+key)


def _inherited_v4(document, lock):
    """Legacy inherited run can be inspected only with its original working base present."""
    from anysolvers.run.configuration import merge
    if c.digest(document) != lock['document_sha'] or document['extends'] != lock['base']['path']:
        raise ValueError('historical configuration changed')
    base = yaml.load(c.read_pinned(lock['base'], 'historical base configuration').decode(), Loader=c.StrictLoader)
    cfg = merge(base, {k:v for k,v in document.items() if k not in ('schema_version','extends')})
    defaults = cfg['agent'].pop('defaults',{})
    cfg['agent']['profiles'] = {k:merge(defaults,v) for k,v in cfg['agent']['profiles'].items()}
    cfg.update({key:copy.deepcopy(lock[key]) for key in ('task','plugins','_pins','run_id','created_at')})
    return cfg


def load(run_id, document, state):
    version = document['schema_version']
    if version in (6, 7):
        from anysolvers.run.configuration import effective
        lock = state['configuration']
        if c.digest(document) != lock.get('document_sha') or lock.get('run_id') != run_id:
            raise ValueError('historical configuration changed')
        cfg = effective(document, lock)
    else:
        cfg = _inherited_v4(document, state['configuration']) if version == 4 else document
        _validate_config(cfg)
    if cfg['run_id'] != run_id or c.digest(cfg) != state['config_sha']:
        raise ValueError('run configuration changed outside a recorded boundary')
    if version == 7:
        manifest = c.parse_json(c.read_pinned(cfg['initialization'], 'shared initialization manifest').decode())
        c._attach_shared(state, manifest)
        for ref in cfg['task']['files'].values():
            c.read_pinned(ref, 'historical task file')
    return cfg


def working_file_changes(cfg):
    """Report historical working-copy differences without restoring old files."""
    changed = []
    for entry in (list(cfg['_pins'].values()) + list(cfg['task']['files'].values())
                  + list(cfg.get('plugins',cfg.get('modules',{})).values())):
        path = c.workspace_file(entry['path'])
        if not path.is_file() or c.sha(path) != entry['sha']:
            changed.append(entry['path'])
    return changed
