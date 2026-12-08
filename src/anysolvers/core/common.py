"""Small file/contract helpers. No model calls or workflow scheduler."""
import copy
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re

import jsonschema

from anysolvers.core.io import (
    StrictLoader, atomic_write, contained, digest, directory_lock, mutation, parse_json,
    read_json, read_yaml, sha, sync_directory, unique, write_json,
)
from anysolvers.run.state import accepted_document, save_state

ENGINE_ROOT = Path(__file__).resolve().parents[3]
# Project paths are anchored here, independent of the caller working directory.
ROOT = Path(os.environ.get("ANYSOLVERS_PROJECT_ROOT", str(ENGINE_ROOT))).expanduser().resolve()
ID = re.compile(r'^[a-z][a-z0-9-]{0,63}$')


def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def logical_path(path):
    path = Path(path).absolute()
    if path.is_relative_to(ENGINE_ROOT):
        relative = path.relative_to(ENGINE_ROOT)
        if _engine_path(relative.parts):
            return str(relative)
    return str(path.relative_to(ROOT))


def identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError('invalid identifier: ' + str(value))
    return value


def validate_schema(schema, obj):
    # Contracts are local self-contained JSON schemas; never fetch a remote reference.
    def walk(value):
        if isinstance(value, dict):
            if '$ref' in value and not value['$ref'].startswith('#'):
                raise ValueError('contract references must be local to the schema')
            for child in value.values(): walk(child)
        elif isinstance(value, list):
            for child in value: walk(child)
    walk(schema)
    jsonschema.Draft202012Validator(schema).validate(obj)


def validate(kind, obj, cfg=None):
    defs = read_json(ENGINE_ROOT / 'src/anysolvers/core/schemas.json')['$defs']
    if kind not in defs:
        if cfg is not None:
            owners = [entry for entry in cfg['modules'].values() if kind in entry['contracts']]
            if owners:
                if len(owners) != 1:
                    raise ValueError('expected one owner for contract: ' + kind)
                from anysolvers.core.module_runtime import output_schema
                return validate_schema(output_schema(owners[0], kind), obj)
        # Inherited configuration documents also reference the shared base types.
        defs.update(read_json(ENGINE_ROOT / 'src/anysolvers/legacy/schemas.json')['$defs'])
        if kind not in defs:
            if cfg is None:
                raise ValueError('module contract requires its configuration: ' + kind)
            raise ValueError('expected one owner for contract: ' + kind)
    validate_schema({'$ref': '#/$defs/' + kind, '$defs': defs}, obj)


def _engine_path(parts):
    # "tools" is still an engine-owned prefix in historical batch locks.
    return parts[:2] in (('src', 'anysolvers'), ('.agents', 'skills')) or parts[:1] in (('tools',), ('modules',))


def workspace_file(relative):
    parts = Path(relative).parts
    if parts and parts[0].casefold() == 'assets':
        raise ValueError('archive paths cannot be used as working inputs')
    if _engine_path(parts):
        return contained(ENGINE_ROOT, relative)
    return contained(ROOT, relative)


def file_ref(path):
    """Record a working file's version without making an archival copy."""
    relative = logical_path(path)
    return {'path': relative, 'sha': sha(workspace_file(relative))}


def read_pinned(entry, label='working file'):
    path = workspace_file(entry['path'])
    if not path.is_file():
        raise ValueError(label + ' missing: ' + entry['path'])
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != entry['sha']:
        raise ValueError(label + ' changed: ' + entry['path'])
    return data


def _benchmark_owner(state, dataset):
    """Resolve the datasets-owned runtime, including shared batch challenge refs."""
    owner = dataset
    if dataset['manifest'].get('benchmark_file') == '@anchor':
        anchors = [record for record in state['deliveries']['dataset'].values()
                   if record['manifest']['purpose'] == 'anchor'
                   and record.get('scope') == 'initialization']
        if len(anchors) != 1 or dataset['manifest']['purpose'] != 'challenge':
            raise ValueError('@anchor requires a batch challenge and one shared anchor')
        owner = anchors[0]
    return owner


def benchmark_environment(run, config, state, dataset, *, load_callbacks=None):
    from anysolvers.benchmark import datasets
    from anysolvers.core.module_runtime import invoke
    owner = _benchmark_owner(state, dataset)
    root = delivery_root(run, owner)
    if 'compact_environment' in owner:
        from anysolvers.benchmark.compact import load_environment
        return load_environment(root, owner, load_callbacks=load_callbacks)
    benchmark = read_json(contained(root, owner['manifest']['benchmark_file']))
    override = state.get('scorer_overrides', {}).get(owner['files'][benchmark['evaluator_file']])
    args = ()
    if override:
        path = contained(run, override['path'])
        if sha(path) != override['sha']:
            raise ValueError('batch scorer changed')
        args = (path,)
    options = {'load_callbacks': load_callbacks} if load_callbacks else {}
    environment = invoke(config, 'datasets', datasets.load_environment,
                         root, owner['manifest'], owner['files'], *args, **options)
    if environment.benchmark['task_id'] != config['task']['task_id']:
        raise ValueError('benchmark task mismatch')
    return environment


def repair_scorer(run, cfg, state, path):
    """Apply the replacement to environments using the anchor's original scorer."""
    datasets = state['deliveries']['dataset']
    anchor = next(d for d in datasets.values() if d['manifest']['purpose'] == 'anchor')
    def original(record):
        owner = _benchmark_owner(state, record)
        benchmark = read_json(contained(delivery_root(run, owner), owner['manifest']['benchmark_file']))
        return owner['files'][benchmark['evaluator_file']]
    key = original(anchor)
    data = path.read_bytes()
    checksum = hashlib.sha256(data).hexdigest()
    overrides = state.setdefault('scorer_overrides', {})
    if checksum == overrides.get(key, {}).get('sha', key):
        return
    relative = 'research/repairs/' + checksum + '.py'
    destination = contained(run, relative)
    exists = destination.exists()
    atomic_write(destination, data)
    overrides[key] = dict(path=relative, sha=checksum)
    affected = {did for did, record in datasets.items() if original(record) == key}
    from anysolvers.benchmark.datasets import check_fixtures
    from anysolvers.core.module_runtime import invoke
    from anysolvers.evaluation import local
    try:
        with local.callbacks(local.configured_python(cfg)) as load_callbacks:
            for did in affected:
                env = benchmark_environment(run, cfg, state, datasets[did], load_callbacks=load_callbacks)
                if 'check_fixtures' in cfg['modules']['datasets']['handlers']:
                    invoke(cfg, 'datasets', check_fixtures, env)
    except Exception:
        if not exists:
            destination.unlink()
        raise
    stale = set(state.get('stale_evaluations', []))
    for eid, summary in state['evaluations'].items():
        if read_json(contained(run, summary))['dataset_id'] in affected:
            stale.add(eid)
    state['stale_evaluations'] = sorted(stale)


def event(run_dir, kind, **fields):
    with (Path(run_dir) / 'events.jsonl').open('a') as f:
        f.write(json.dumps({'at': utc(), 'kind': kind, **fields}, ensure_ascii=False, allow_nan=False) + '\n')
        f.flush()
        os.fsync(f.fileno())


def shared_records(manifest, benchmark_path=None):
    """Build a read view of problem assets without adding them to the batch ledger."""
    records = copy.deepcopy(manifest['deliveries'])
    for deliveries in records.values():
        for record in deliveries.values():
            record['scope'] = 'initialization'
            if benchmark_path is not None:
                record['benchmark'] = benchmark_path
    return records


def _attach_shared(state, manifest, benchmark_path=None):
    local = state['deliveries']
    if any('scope' in record or 'compact_environment' in record
           for records in local.values() for record in records.values()):
        raise ValueError('persisted deliveries cannot claim shared initialization scope')
    for kind, records in shared_records(manifest, benchmark_path).items():
        if records.keys() & local[kind].keys():
            raise ValueError('batch delivery shadows shared initialization')
        local[kind] = {**records, **local[kind]}


def run_path(run_id):
    return contained(ROOT, Path('runs') / run_identifier(run_id))


def run_identifier(value):
    """A study/number reference, or a historical flat run ID for inspection."""
    if not isinstance(value, str):
        raise ValueError('invalid run reference')
    parts = value.split('/')
    if len(parts) == 1:
        return identifier(value)
    if len(parts) != 2 or not re.fullmatch(r'(?:00[1-9]|0[1-9][0-9]|[1-9][0-9]{2,})', parts[1]):
        raise ValueError('expected study/001 numbered run reference')
    identifier(parts[0])
    return value


def delivery_root(run, record):
    if record.get('scope') == 'initialization':
        if 'benchmark' in record:
            if 'compact_environment' in record:
                return ROOT if record['benchmark'] == '.' else contained(ROOT, record['benchmark'])
            return contained(ROOT, record['benchmark']).parent
        relative = Path(run).relative_to(ROOT / 'runs')
        run_identifier(str(relative))
        if len(relative.parts) != 2:
            raise ValueError('shared initialization requires a numbered batch')
        return contained(Path(run).parent, 'initialization')
    if 'scope' in record:
        raise ValueError('unknown delivery scope')
    return Path(run)


def output_relative(run_id, kind, filename):
    run_identifier(run_id)
    path = Path('evaluations') / filename
    if '/' in run_id:
        area = {'evaluation': 'research', 'final_evaluation': 'final'}[kind]
        path = area / path
    return str(path)


def load_run(run_id, read_only=False, replacing_slot=None, proposed=None, *, use_accepted_document=False):
    run = run_path(run_id)
    state = copy.deepcopy(proposed) if proposed is not None else read_json(run / 'state.json')
    from anysolvers.run import method_pin
    pin = method_pin.existing(run, state.get('method'))
    commit = state.get('configuration', {}).get('method_commit')
    if commit is not None:
        if not pin or commit != pin['commit']:
            raise ValueError('configuration differs from the pinned method commit')
        method_pin.verify_checkout(commit)
    elif pin:
        method_pin.verify_checkout(pin['commit'], clean=False)
    if use_accepted_document and not read_only:
        raise ValueError('only a read-only view can use the accepted run configuration')
    if use_accepted_document and 'accepted_run_document' in state:
        document = accepted_document(run, state)
    else:
        document = read_yaml(run / 'run.yaml')
    from anysolvers.legacy import historical as history
    historical = history.read_only(document)
    if historical:
        if not read_only:
            raise ValueError('historical run is read-only; initialize a new run')
        cfg = history.load(run_id, document, state)
    else:
        validate('benchmark_run_document' if document.get('schema_version') == 9 else 'run_document', document)
        lock = state.get('configuration', {})
        if lock.get('run_id') != run_id or digest(document) != lock.get('document_sha'):
            raise ValueError('run configuration changed outside a recorded boundary')
        from anysolvers.run.configuration import effective
        cfg = effective(document, lock)
        from anysolvers.core.execution import validate_execution
        validate_execution(cfg)
        if cfg['run_id'] != run_id or digest(cfg) != state['config_sha']:
            raise ValueError('run configuration changed outside a recorded boundary')
        if 'benchmark' in cfg:
            from anysolvers.benchmark import benchmark
            if state.get('benchmark_snapshot'):
                from anysolvers.benchmark.revisions import load_frozen
                root, initialization = load_frozen(run, state, cfg['benchmark'])
                _attach_shared(state, initialization, state['benchmark_snapshot'])
            else:
                root, initialization = benchmark.load(cfg['benchmark']['path'])
                if benchmark.reference(root, initialization) != cfg['benchmark']:
                    raise ValueError('benchmark changed since this batch was initialized')
                _attach_shared(state, initialization, cfg['benchmark']['path'])
        else:
            from anysolvers.legacy.study import load as load_study
            read_pinned(cfg['initialization'], 'shared initialization manifest')
            _, initialization = load_study(run_id.split('/')[0], require_sealed=True)
            _attach_shared(state, initialization)
        for entry in list(cfg['_pins'].values()) + list(cfg['task']['files'].values()):
            read_pinned(entry, 'trusted runtime or task file')
        if commit is None:
            from anysolvers.core.module_runtime import verify
            for slot, entry in cfg['modules'].items():
                if slot != replacing_slot:
                    verify(entry)
    for records in state['deliveries'].values():
        for record in records.values():
            if (not historical and 'compact_environment' not in record and
                    read_json(contained(delivery_root(run,record), record['manifest_path'])) != record['manifest']):
                raise ValueError('sealed delivery changed: metadata differs from manifest')
            for relative, expected in record['files'].items():
                if sha(contained(delivery_root(run,record), relative)) != expected:
                    raise ValueError('sealed delivery changed: ' + relative)
    from anysolvers.core import ledger
    for eid in state.get('evaluation_hashes', {}):
        ledger.verified(run, state, eid)
    for ref in state.get('scorer_overrides', {}).values():
        if sha(contained(run, ref['path'])) != ref['sha']:
            raise ValueError('batch scorer changed')
    for versions in state.get('evaluation_history', {}).values():
        for version in versions:
            path = contained(run, version['summary'])
            summary = read_json(path)
            if (sha(path) != version['summary_sha'] or
                    sha(contained(run, summary['details_file'])) != version['results_sha']):
                raise ValueError('historical evaluation changed')
            if 'source_snapshot' in summary:
                ledger.snapshot_bytes(run, summary)
    return run, cfg, state


def implementation_digest(cfg):
    from anysolvers.core.module_runtime import binding_for
    if 'method_commit' in cfg:
        return digest({'commit': cfg['method_commit'], 'bindings': {
            slot: binding_for(entry) for slot, entry in cfg['modules'].items()}})
    files = {ref['path']: ref['sha'] for ref in cfg['_pins'].values()}
    builtins = {}
    for slot, entry in cfg['modules'].items():
        files[entry['path']] = entry['sha']
        files.update({ref['path']: ref['sha'] for ref in entry['resources'].values()})
        if binding_for(entry) != entry['path']:
            builtins[slot] = entry['id']
    # Different built-in strategies can intentionally share every source file.
    # Preserve the previous digest format for descriptor-only batch locks.
    return digest({'files': files, 'builtins': builtins}) if builtins else digest(files)


def safe_boundary(state):
    if any(s['status'] == 'active' for s in state['sessions']):
        raise ValueError('end active research sessions first')
    if state.get('selection'):
        raise ValueError('selection already frozen')
