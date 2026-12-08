"""Resolve the version 5 base and sparse, inherited run documents (versions 6–8)."""
import copy

import yaml

from anysolvers.core import common as c


def read_base(path):
    raw = c.read_yaml(c.workspace_file(path))
    if raw.get('schema_version') != 5:
        raise ValueError('base requires schema_version 5 and explicit agent profiles; chained extends is unsupported')
    c.validate('config_template', raw)
    return raw


def overlay(document, base, default_methods=None):
    from anysolvers.run.configuration import merge, normalize
    name = {6:'legacy_run_document',7:'legacy_batch_document'}.get(document.get('schema_version'),'run_document')
    c.validate(name, document)
    # Run document version describes storage, not the effective configuration schema.
    values = {k: v for k, v in document.items() if k not in ('schema_version', 'extends', 'initialization')}
    settings = merge(base, values)
    if 'target' in values.get('compute', {}):
        # The batch replaces the entire destination, including a previous SSH interpreter.
        settings['compute']['target'] = values['compute']['target']
    return normalize(settings, default_methods)


def frozen_base(lock):
    raw = yaml.load(c.read_pinned(lock['base'], 'base configuration').decode('utf-8'),
                    Loader=c.StrictLoader)
    c.validate('config_template', raw)
    return raw


def settings(document, lock, default_methods):
    if document['extends'] != lock['base']['path']:
        raise ValueError('base configuration reference changed')
    cfg = overlay(document, frozen_base(lock), default_methods)
    if document['schema_version'] in (7,8):
        if document.get('initialization') != lock['initialization']['path']:
            raise ValueError('shared initialization reference changed')
        cfg['initialization'] = copy.deepcopy(lock['initialization'])
    elif document['schema_version'] == 6 and cfg['task'] != lock['task']['path']:
        raise ValueError('task reference differs from frozen task')
    return cfg
