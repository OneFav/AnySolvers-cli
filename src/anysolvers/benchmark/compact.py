"""Adapt a compact, human-authored problem package to a research batch in memory."""
from types import SimpleNamespace

import yaml

from anysolvers.benchmark import datasets, layout
from anysolvers.core import common as c
from anysolvers.core.module_runtime import output_schema, read_module
from anysolvers.evaluation import local


def _frontmatter(path):
    lines = path.read_text(encoding='utf-8').splitlines()
    if not lines or lines[0].strip() != '---':
        raise ValueError('research requires task.md frontmatter with objective.direction (minimize or maximize)')
    try:
        end = lines.index('---', 1)
    except ValueError:
        raise ValueError('task.md frontmatter requires a closing ---') from None
    values = yaml.load('\n'.join(lines[1:end]), Loader=c.StrictLoader)
    if not isinstance(values, dict) or not isinstance(values.get('objective'), dict):
        raise ValueError('task.md frontmatter requires an objective with direction')
    return values


def load(root, *, validate=False, local_python=None, published_root=None):
    hashes = layout.files(root)
    meta = _frontmatter(root / 'task.md')
    # Compact package identity covers the task, scorer and datasets. Only their
    # contracts are needed here. The batch records its method independently.
    modules = {'task': read_module('problem-spec', contracts_only=True),
               'datasets': read_module('stratified-holdout', contracts_only=True)}
    objective = {'name': 'score', 'aggregation': 'mean_if_all_valid', **meta['objective']}
    try:
        task_id = c.identifier(meta.get('task_id', root.name))
    except ValueError as exc:
        raise ValueError(f'{exc}; set task_id in task.md frontmatter (for example, task_id: my-project)') from exc
    c.validate_schema(output_schema(modules['task'], 'task')['properties']['objective'], objective)
    location = published_root or root
    if location.is_relative_to(c.ROOT):
        location = location.relative_to(c.ROOT)
    task_ref = {'path': str(location / 'task.md'), 'sha': hashes['task.md']}
    task = {'task_id': task_id, 'path': task_ref['path'],
            'files': {'description_file': task_ref}, 'objective': objective}
    protocol = meta.get('protocol', {'kind': 'function'})
    c.validate_schema(output_schema(modules['datasets'], 'benchmark')['properties']['protocol'], protocol)
    assets = {name: sha for name, sha in hashes.items()
              if name.startswith('env/') or name == 'know/baseline.py'}
    environment = {'protocol': protocol, 'task_id': task_id, 'benchmark_id': task_id,
                   'evaluator_file': 'env/evaluate.py', 'baseline_file': 'know/baseline.py',
                   'support_files': sorted(name for name in assets if name.startswith('env/')
                                           and name not in ('env/evaluate.py', 'env/fixtures.json'))}
    if 'env/fixtures.json' in assets:
        environment['tests_file'] = 'env/fixtures.json'
    records = {}
    for dataset_id, purpose in layout.splits(hashes).items():
        c.identifier(dataset_id)
        relative = 'data/' + dataset_id + '.jsonl'
        data = {'task_id': task_id, 'dataset_id': dataset_id, 'purpose': purpose, 'cases_file': relative}
        records[dataset_id] = {'manifest': data, 'manifest_path': relative,
                               'files': {**assets, relative: hashes[relative]},
                               'compact_environment': environment}
    if validate:
        with local.callbacks(local_python) as load_callbacks:
            _validate(root, records, modules, load_callbacks)
        if layout.files(root) != hashes:
            raise ValueError('benchmark files changed during initialization')
    return {'task': task, 'modules': modules, 'deliveries': {'dataset': records, 'ideas': {}},
            'compact_reference': layout.reference(published_root or root, hashes)}


def _environment_assets(record):
    definition = record['compact_environment']
    names = [definition['evaluator_file'], definition['baseline_file'], *definition['support_files']]
    if 'tests_file' in definition:
        names.append(definition['tests_file'])
    return {name: record['files'][name] for name in names}


def environment_signature(record):
    return c.digest({'definition': record['compact_environment'], 'assets': _environment_assets(record)})


def load_environment(root, record, *, load_callbacks=None):
    """Resolve pinned scorer callbacks and any helpers bundled beside the evaluator."""
    from anysolvers.evaluation.runner import load_package_evaluator
    definition = record['compact_environment']
    assets = _environment_assets(record)
    if any(c.sha(c.contained(root, name)) != sha for name, sha in assets.items()):
        raise ValueError('benchmark environment changed since registration')
    signature = environment_signature(record)
    evaluator = c.contained(root, definition['evaluator_file'])
    callbacks = ['validate_input'] + (['score'] if definition['protocol']['kind'] == 'function'
                                      else ['reset', 'step', 'score_episode'])
    module = (load_callbacks(evaluator, callbacks, package=signature) if load_callbacks
              else load_package_evaluator(evaluator, signature))
    for name in callbacks:
        if not callable(getattr(module, name, None)):
            raise ValueError('env/evaluate.py missing callback: ' + name)
    fixtures = c.read_json(c.contained(root, definition['tests_file'])) if 'tests_file' in definition else None
    return SimpleNamespace(**{name: getattr(module, name) for name in callbacks},
        compact=True, root=root, protocol=definition['protocol'], benchmark=definition,
        signature=signature, file_hashes=assets, fixtures=fixtures, evaluator_path=evaluator,
        baseline_path=c.contained(root, definition['baseline_file']), baseline_sha=assets[definition['baseline_file']])


def _validate(root, records, modules, load_callbacks):
    env = load_environment(root, records['dev'], load_callbacks=load_callbacks)
    if env.fixtures is not None:
        datasets.check_fixtures(env)
    row_schema = output_schema(modules['datasets'], 'case_row')
    dev, final = set(), set()
    for key, record in records.items():
        ids, inputs = set(), set()
        with c.contained(root, record['manifest_path']).open(encoding='utf-8') as stream:
            for line in stream:
                if not line.strip():
                    continue
                row = c.parse_json(line)
                c.validate_schema(row_schema, row)
                fingerprint = c.digest(row['input'])
                if row['case_id'] in ids or fingerprint in inputs:
                    raise ValueError('duplicate case or input in data/' + key + '.jsonl')
                ids.add(row['case_id'])
                inputs.add(fingerprint)
                env.validate_input(row['input'])
        if not ids:
            raise ValueError('empty benchmark dataset: ' + key)
        (final if key == 'final' else dev).update(inputs)
    if final & dev:
        raise ValueError('final/development input overlap')
