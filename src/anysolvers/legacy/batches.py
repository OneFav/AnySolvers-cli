"""Initialize and resume batches backed by a shared study or a v1 benchmark index."""
import copy

from anysolvers.core.common import contained, file_ref, read_json, validate
from anysolvers.legacy import study
from anysolvers.run.configuration import overlay, read_base


def init_study_batch(run_id, run, draft, config_path, flags):
    from anysolvers.run.run import _init
    if not (run.parent/'initialization/manifest.json').is_file() and draft is None:
        raise ValueError('supply a benchmark in --plan or with --benchmark, or prepare a numbered run.yaml')
    root, manifest = study._load(run.parent.name, require_sealed=True)
    shared = file_ref(root/'manifest.json')
    document = _legacy_document(draft, config_path, shared, run.parent)
    base = read_base(document['extends'])
    if not (run/'state.json').exists():
        if draft is None:
            document['budgets'] = {key:base['budgets'][key] for key in ('researchers','rounds_per_researcher')}
        if flags:
            document.setdefault('budgets', {}).update(flags)
        return _init(run_id, document, base, root, manifest, shared)
    if any(overlay(document, base)['budgets'][key] != value for key, value in flags.items()):
        raise ValueError('change the budget in this batch run.yaml and resume')


def _legacy_document(draft, config_path, shared, directory):
    if draft is None:
        if not config_path:
            raise ValueError('specify --config or prepare a numbered batch run.yaml first')
        document = {'schema_version':8, 'extends':config_path}
    else:
        validate('run_document', draft)
        if config_path and config_path != draft['extends']:
            raise ValueError('draft extends a different base configuration; edit this batch or request --new-batch')
        document = copy.deepcopy(draft)
    if document.get('initialization', shared['path']) != shared['path']:
        raise ValueError('batch must use its own study initialization')
    document['initialization'] = shared['path']
    for prior in directory.iterdir():
        if not prior.name.isascii() or not prior.name.isdigit():
            continue
        prior = contained(directory, prior.name)
        if prior.is_dir() and (prior/'state.json').is_file():
            lock = read_json(contained(prior,'state.json')).get('configuration', {})
            if 'benchmark' not in lock and lock.get('initialization') != shared:
                raise ValueError('shared initialization differs from an existing batch')
    return document


def resume_legacy_batch(run, run_id, document, state, scorer, scorer_change):
    from anysolvers.benchmark import benchmark
    from anysolvers.run.run import _accept_resume
    old = state['configuration']
    if 'benchmark' in old:
        if scorer or scorer_change != 'auto':
            raise ValueError('scorer revisions require a compact benchmark or legacy study')
        root, manifest = benchmark.load(document['benchmark'])
        source, shared, base = 'benchmark', benchmark.reference(root, manifest), None
    else:
        if document.get('schema_version') != 8:
            raise ValueError('legacy batch configuration version changed')
        root, manifest = study.load(run_id.split('/')[0], require_sealed=True)
        source, shared, base = 'initialization', file_ref(root/'manifest.json'), read_base(document['extends'])
    if old['run_id'] != run_id or old[source] != shared:
        raise ValueError(source + ' or run identity changed')
    return _accept_resume(run, run_id, document, state, root, manifest, shared,
                          source=source, base=base, scorer=scorer)
