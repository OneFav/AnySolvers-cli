"""Read indexed v1 packages and verify their published datasets and rules."""
from functools import partial
from pathlib import Path

from anysolvers.benchmark.layout import INDEX
from anysolvers.core import common as c
from anysolvers.core.module_runtime import invoke, read_module


def _package_file(root, folder, relative):
    if not isinstance(relative, str) or Path(relative).parts[:1] != (folder,):
        raise ValueError(f'benchmark asset must be under {folder}/: {relative}')
    return c.contained(root, relative)


def load(index_file, *, validate=False, local_python=None):
    root = index_file.parent
    index_sha = c.sha(index_file)
    index = c.read_yaml(index_file)
    if (not isinstance(index, dict) or set(index) != {'schema_version', 'task', 'datasets'}
            or type(index['schema_version']) is not int or index['schema_version'] != 1):
        raise ValueError('expected benchmark.yaml with schema_version 1, task and datasets')
    if not isinstance(index['datasets'], list) or not index['datasets']:
        raise ValueError('benchmark.yaml must list its dataset manifests')

    # These readers define the v1 interchange format, independent of the methods
    # or parameters chosen for any particular research run.
    modules = {'task': read_module('problem-spec'),
               'datasets': read_module('stratified-holdout')}
    task_path = _package_file(root, 'task', index['task'])
    cfg = {'task': str(task_path.relative_to(c.ROOT)), 'modules': modules}
    if local_python:
        cfg['compute'] = {'target': {'mode': 'local', 'python': local_python}}
    task = invoke(cfg, 'task', 'prepare', cfg)
    if task['files']['description_file']['path'] == task['path']:
        raise ValueError('task description must be a separate file')
    cfg.update(task=task, budgets={'max_cases_per_dataset': None})

    records = {'dataset': {}, 'ideas': {}}
    asset = partial(_package_file, root, 'datasets')
    method = modules['datasets']
    for relative in index['datasets']:
        data_path = asset(relative)
        data_sha = c.sha(data_path)
        data = c.read_json(data_path)
        names = invoke(cfg, 'datasets', 'inventory', root, data)
        key = data['dataset_id']
        if key in records['dataset']:
            raise ValueError('duplicate benchmark dataset: ' + key)
        if data['task_id'] != task['task_id'] or data['benchmark_file'] == '@anchor':
            raise ValueError('each benchmark dataset must reference this task and its scoring rules')

        files = {name: c.sha(asset(name)) for name in names}
        files[relative] = data_sha
        if validate:
            # The reader verifies a published dataset, whose original generator
            # need not be installed as an AnySolvers method.
            producer = {'id': data['generator']['plugin_id'], 'capabilities': method['capabilities']}
            invoke(cfg, 'datasets', 'validate_delivery', root, cfg, {'deliveries': records},
                   data, asset, producer)
        records['dataset'][key] = {'manifest_path': relative, 'manifest': data, 'files': files}
    if sum(record['manifest']['purpose'] == 'anchor' for record in records['dataset'].values()) != 1:
        raise ValueError('benchmark requires exactly one anchor dataset')
    manifest = {'schema_version': 2, 'status': 'sealed', 'task': task, 'modules': modules,
                'deliveries': records, 'index_sha': index_sha}
    if validate and any(c.sha(c.contained(root, name)) != expected
                        for name, expected in _asset_hashes(root, manifest).items()):
        raise ValueError('benchmark inputs changed during validation')
    return root, manifest


def _asset_hashes(root, manifest):
    files = {INDEX: manifest['index_sha']}
    for ref in manifest['task']['files'].values():
        relative = c.contained(c.ROOT, ref['path']).relative_to(root)
        files[str(relative)] = ref['sha']
    for record in manifest['deliveries']['dataset'].values():
        for name, expected in record['files'].items():
            if files.setdefault(name, expected) != expected:
                raise ValueError('shared benchmark asset changed while reading: ' + name)
    return files


def reference(root, manifest):
    """A location plus a content identity independent of installation and run settings."""
    return {'path': str((root / INDEX).relative_to(c.ROOT)),
            'sha': c.digest(_asset_hashes(root, manifest))}
