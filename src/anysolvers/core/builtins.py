"""Built-in research operations and the contracts they own."""


DEFAULTS = {
    'task': 'problem-spec', 'datasets': 'stratified-holdout', 'ideas': 'diverse-hypotheses',
    'research': 'notebook-collaboration', 'evaluation': 'queued-python',
    'selections': 'evidence-iteration', 'final': 'frozen-holdout',
}


def _operations(**groups):
    return {operation: source + '.py' for source, names in groups.items() for operation in names.split()}


_DATASETS = _operations(datasets='validate_delivery inventory load_environment check_fixtures',
                        resources='recommend_compute')

# Each source is relative to its owning CLI package. The default contract has
# the same name as its JSON file, and native delegation is specific to research.
METHODS = {
    'problem-spec': dict(kind='task', source='benchmark/task.py', outputs='task',
                         operations=_operations(task='prepare')),
    'stratified-holdout': dict(kind='datasets', source='benchmark/datasets.py', outputs='dataset',
                               contracts='case_row benchmark fixtures', operations=_DATASETS,
                               defaults={'count': None, 'seed': 7},
                               capabilities={'dataset_purposes': ['anchor', 'challenge', 'final'],
                                             'candidate_feedback': False}),
    'feedback-challenges': dict(kind='datasets', source='benchmark/datasets.py', outputs='dataset',
                                contracts='case_row benchmark fixtures', operations=_DATASETS,
                                capabilities={'dataset_purposes': ['challenge'], 'candidate_feedback': True}),
    'diverse-hypotheses': dict(kind='ideas', source='research/schemas/ideas.json', outputs='ideas'),
    'notebook-collaboration': dict(kind='research', source='research/runtime.py', outputs='candidate',
                                   contracts='notebook share reuse request', files='program.py sessions.py journal.py timing.py budgets.py',
                                   operations=_operations(client='direct', runtime='begin_session activate_session '
                                                          'resume_session end_session validate_delivery exchange admit audit reconcile'),
                                   capabilities={'session_experiments': True, 'private_notebooks': True,
                                                 'shared_findings': True}),
    'queued-python': dict(kind='evaluation', source='evaluation/measurements.py', outputs='evaluation',
                          files='executor.py runner.py ssh.py ssh_worker.py retention.py remote_jobs.py receipts.py local.py',
                          operations=_operations(measurements='evaluate retry reconcile preflight '
                                                  'evaluation_active resource_contract', receipts='details'),
                          defaults={'trace_retention': 'summary'},
                          capabilities={'short_state_transactions': True, 'trusted_feedback': True}),
    'evidence-iteration': dict(kind='selections', source='results/iterations.py', outputs='iteration',
                               contracts='method_report', files='evidence.py report_wiki.py',
                               operations=_operations(iterations='context validate_delivery evidence',
                                                      reports='report_context report_submit report_audit pending_reports record_round'),
                               capabilities={'researcher_authored': True, 'method_reports': True}),
    'frozen-holdout': dict(kind='final', source='results/holdout.py', outputs='report figure',
                           operations=_operations(holdout='select recommendation gate validate_delivery')),
    'evidence-charts': dict(kind='visualization', source='results/holdout.py', outputs='figure',
                            operations=_operations(holdout='validate_delivery')),
}


def source(name):
    return 'src/anysolvers/' + METHODS[name]['source']


def metadata(name):
    method = METHODS[name]
    kind = method['kind']
    outputs = method['outputs'].split()
    contracts = outputs + method.get('contracts', '').split()
    meta = dict(id=name, kind=kind, version='1', accepts=[], produces=outputs,
                execution={'mode': 'main', 'delegates': {'researcher': 'research'} if kind == 'research' else {}},
                contracts={key: f'schemas/{key}.json' for key in contracts},
                handlers=method.get('operations', {}), files=method.get('files', '').split(),
                defaults=method.get('defaults', {}), capabilities=method.get('capabilities', {}))
    if meta['defaults']:
        meta['parameters'] = 'schemas/params.json'
    return meta
