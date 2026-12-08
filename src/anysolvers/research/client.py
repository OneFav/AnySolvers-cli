"""Session-scoped researcher tools. No model calls, no score-writing by agents."""
import fcntl

from anysolvers.core import common as c
from anysolvers.evaluation import measurements as evaluation
from anysolvers.core.module_runtime import invoke, output_schema
from anysolvers.research import runtime as r
from anysolvers.research import program


def session(state, sid):
    found = [s for s in state['sessions'] if s['session_id'] == sid]
    if len(found) != 1:
        raise ValueError('unknown researcher session')
    return found[0]


def visible_evidence(run, cfg, state, sid, eid, records=None):
    owner = session(state, sid)
    summary = r._development(run, cfg, state, eid)  # excludes final, verifies sealed metrics
    if summary['candidate_id'] == 'baseline':
        return summary
    candidate = state['deliveries']['candidate'][summary['candidate_id']]['manifest']
    if session(state, candidate['session_id'])['actor'] == owner['actor']:
        return summary
    if records is None:
        records = r.audit(run, cfg, state)
    for record in records.values():
        if record['kind'] == 'finding' and any(
                e['evaluation_id'] == eid for e in record['payload']['trusted_evidence']):
            return summary
    raise ValueError('private evaluation is not published to this researcher')


def _deliver(run, cfg, state, sid, kind, relative):
    from anysolvers.run.run import deliver
    # A final hypothesis/iteration is part of closing a session after admission ends.
    if kind == 'iteration':
        r.active(state, sid)
    else:
        r._admit(cfg, state, sid)
    data = c.read_json(c.contained(run, relative))
    slot = 'research' if kind == 'candidate' else 'selections'
    c.validate_schema(output_schema(cfg['modules'][slot], kind), data)
    author = 'session_id' if kind == 'candidate' else 'author_session'
    if data.get(author) != sid:
        raise ValueError('delivery author differs from caller session')
    if kind == 'iteration':
        for eid in data['evidence_ids']:
            visible_evidence(run, cfg, state, sid, eid)
        own = {s['session_id'] for s in state['sessions'] if s['actor'] == session(state, sid)['actor']}
        parent = state['deliveries']['candidate'].get(data['parent_candidate'])
        if parent and parent['manifest']['session_id'] not in own:
            published = {v['payload']['candidate']['candidate_id'] for v in r.audit(run,cfg,state).values()
                         if v['kind']=='finding' and v['payload']['candidate']}
            if data['parent_candidate'] not in published:
                raise ValueError('iteration parent is private to another researcher')
        for iid in data['history_iteration_ids']:
            history = state['deliveries']['iteration'].get(iid)
            if history is None:
                raise ValueError('unknown history iteration reference: ' + iid)
            if history['manifest']['author_session'] not in own:
                raise ValueError('private iteration history belongs to another researcher')
    key = data[kind + '_id']
    existing = state['deliveries'][kind].get(key)
    if existing:
        if existing['manifest_path'] != relative or existing['manifest'] != data:
            raise ValueError('delivery ID already belongs to a different artifact')
        return {'kind': kind, 'id': key, 'cached': True}
    return deliver(run, cfg, state, kind, relative, slot)


def _freeze_draft(run, cfg, state, records, sid, request_id, draft, parent):
    """Capture a mutable session draft once under the request's candidate ID."""
    source = c.contained(run, draft)
    if not source.is_relative_to(run / 'research/drafts' / sid) or source.suffix != '.py':
        raise ValueError('source must be a .py draft under research/drafts/' + sid)
    package = 'research/candidates/' + request_id
    relative = package + '/manifest.json'
    manifest = dict(schema_version=1, candidate_id=request_id, task_id=cfg['task']['task_id'],
                    source_file=package + '/solver.py', entrypoint='solve(case)', dependencies=[],
                    parent_id=parent, rationale='Submitted from ' + draft, session_id=sid)
    previous = state['deliveries']['candidate'].get(request_id)
    if previous:
        if previous['manifest_path'] != relative or previous['manifest'] != manifest:
            raise ValueError('candidate ID already belongs to a different submission')
        return relative
    r.validate_candidate(cfg, state, manifest, records)
    with source.open('rb') as stream:
        data = stream.read(65537)
    if len(data) > 65536:
        raise ValueError('source too large')
    snapshot = c.contained(run, manifest['source_file'])
    manifest_path = c.contained(run, relative)
    # Never replace existing files. An interrupted write may leave exactly this draft.
    if snapshot.exists() and snapshot.read_bytes() != data:
        raise ValueError('candidate snapshot already exists with different source')
    if manifest_path.exists() and c.read_json(manifest_path) != manifest:
        raise ValueError('candidate manifest already exists with different metadata')
    if not snapshot.exists():
        c.atomic_write(snapshot, data)
    if not manifest_path.exists():
        c.write_json(manifest_path, manifest)
    return relative


def direct(run_id, operation, session_id=None, relative=None, request_id=None,
           dataset_id=None, evaluation_id=None, probe=False, case_id=None, details=False, wiki_query=None,
           source=None, parent=None, quiet_replay=False, argv=None, shorthand=False, bundle=None):
    if operation == 'program':
        run, _, state = c.load_run(run_id)
        session(state, session_id)
        datasets = state['deliveries']['dataset']
        if dataset_id is None:
            anchors = [key for key, rec in datasets.items() if rec['manifest']['purpose'] == 'anchor']
            if len(anchors) != 1:
                raise ValueError('expected one anchor dataset; choose development data with --dataset')
            dataset_id = anchors[0]
        if dataset_id not in datasets or datasets[dataset_id]['manifest']['purpose'] not in ('anchor', 'challenge'):
            raise ValueError('research requests permit development datasets only')
        sealed = state['deliveries']['candidate'].get(request_id)
        if sealed:
            manifest = sealed['manifest']
            if (manifest['entrypoint'] != 'command' or manifest['session_id'] != session_id
                    or manifest['parent_id'] != parent):
                raise ValueError('candidate ID already belongs to a different program')
            _, requested = program.workspace(run, session_id, argv, shorthand, replay=True)
            if c.read_json(c.contained(run, manifest['source_file']))['argv'] != requested:
                raise ValueError('candidate ID already belongs to a different command')
            return direct(run_id, 'evaluate', session_id=session_id, request_id=request_id,
                          dataset_id=dataset_id, relative=sealed['manifest_path'], probe=probe,
                          quiet_replay=True)
        with program.capture(run, session_id, argv, shorthand) as captured:
            if request_id is None:
                request_id = 'cmd-' + c.digest([session_id, dataset_id, parent, probe, captured[1]])[:32]
            return direct(run_id, 'evaluate', session_id=session_id, request_id=request_id,
                          dataset_id=dataset_id, parent=parent, probe=probe, quiet_replay=True,
                          bundle=captured)
    if wiki_query is not None and operation not in ('context', 'workspace'):
        raise ValueError('wiki query only applies to context')
    if operation in ('context', 'workspace', 'checkpoint', 'share', 'reuse', 'audit'):
        kind = 'notebook' if operation == 'checkpoint' else operation
        return r.exchange(run_id, kind, session_id=session_id, relative=relative, wiki_query=wiki_query)
    arguments = (run_id, operation, session_id, relative, request_id, dataset_id,
                 evaluation_id, probe, case_id, details, source, parent, quiet_replay, bundle)
    if operation != 'evaluate' or not request_id:
        return _direct(*arguments)
    c.identifier(request_id)
    locks = c.run_path(run_id) / 'research/.requests'
    locks.mkdir(exist_ok=True)
    # Cover preflight as well as registration, so duplicate callers share one wait.
    with (locks / (request_id + '.client.lock')).open('a+') as lease:
        fcntl.flock(lease, fcntl.LOCK_EX)
        return _direct(*arguments)


def _direct(run_id, operation, session_id=None, relative=None, request_id=None,
            dataset_id=None, evaluation_id=None, probe=False, case_id=None, details=False,
            source=None, parent=None, quiet_replay=False, bundle=None):
    run = c.run_path(run_id)
    if operation == 'evaluate':
        if not request_id or not dataset_id or sum(map(bool, (relative, source, bundle))) != 1:
            raise ValueError('evaluate needs a request ID, dataset and one candidate source')
        if (source or bundle) and (request_id == 'baseline' or len(request_id) > 54 or request_id.endswith('-response')):
            raise ValueError('invalid or reserved request ID for candidate snapshot')
        with c.mutation(run, wait=True):
            _, cfg, state = c.load_run(run_id)
            records = r.audit(run, cfg, state)
            prior = records.get(request_id)
            if prior and (prior['kind'] != 'request' or prior['session_id'] != session_id
                          or ((source or bundle) and prior['payload']['candidate_id'] != request_id)):
                raise ValueError('request ID belongs to a different request')
            needs_preflight = prior is None
            if needs_preflight:
                owner = r._admit(cfg, state, session_id)
                r.check_evaluation_budget(cfg, state, records, owner['actor'])
                c.identifier(request_id)
                dataset = state['deliveries']['dataset'].get(dataset_id)
                if not dataset or dataset['manifest']['purpose'] not in ('anchor','challenge'):
                    raise ValueError('research requests permit development datasets only')
                preflight_token = r.begin_preflight(run, cfg, state, session_id, request_id)
        if needs_preflight:
            try:
                # Preserve the zero-argument handler for batches using legacy defaults.
                compute = cfg['compute']
                options = {'target': compute['target']} if 'target' in compute else {}
                invoke(cfg, 'evaluation', evaluation.preflight, **options)
            finally:
                r.finish_preflight(run_id, session_id, preflight_token)
    # Registration and state updates are short transactions; never hold during solving.
    with c.mutation(run, wait=True):
        run, cfg, state = c.load_run(run_id)
        current = session(state, session_id)
        records = r.audit(run, cfg, state)
        if operation == 'evaluate':
            c.identifier(request_id)
            eid = evaluation_id or request_id + '-eval'
            c.identifier(eid)
            if request_id not in records:
                # Recheck after preflight under the registration lock, before publishing a candidate.
                r.check_evaluation_budget(cfg, state, records, current['actor'])
            if source:
                relative = _freeze_draft(run, cfg, state, records, session_id, request_id, source, parent)
            elif bundle:
                relative = program.install(run, cfg, state, records, session_id, request_id, parent, bundle)
            data = c.read_json(c.contained(run, relative))
            payload = dict(id=request_id, session_id=session_id,
                candidate_id=data.get('candidate_id'), dataset_id=dataset_id,
                evaluation_id=eid, probe=probe)
            existing = records.get(request_id)
            if existing and (existing['kind'] != 'request' or existing['payload'] != payload):
                raise ValueError('request ID belongs to a different request')
            if existing:
                # load_run has already reverified all sealed candidate files.
                sealed = state['deliveries']['candidate'].get(payload['candidate_id'])
                if not sealed or sealed['manifest_path'] != relative or sealed['manifest'] != data:
                    raise ValueError('request candidate manifest changed')
                response = records.get(request_id + '-response')
                if response:
                    if quiet_replay and 'budget_notice' in response['payload']:
                        response = dict(response, payload={k: v for k, v in response['payload'].items()
                                                           if k != 'budget_notice'})
                    previous = response['payload'].get('evaluation')
                    if previous:
                        eid = previous['evaluation_id']
                        if eid in state.get('stale_evaluations', []):
                            raise ValueError('evaluation requires rescoring')
                        if eid in state.get('evaluation_history', {}):
                            payload = dict(response['payload'], evaluation=r._development(run, cfg, state, eid),
                                           cached=True, summary_file=state['evaluations'][eid])
                            return dict(response, payload=payload)
                    return response
            else:
                dataset = state['deliveries']['dataset'].get(dataset_id)
                if not dataset or dataset['manifest']['purpose'] not in ('anchor', 'challenge'):
                    raise ValueError('research requests permit development datasets only')
                _deliver(run, cfg, state, session_id, 'candidate', relative)
                r.reserve(run, cfg, state, session_id, payload)
        elif operation == 'iteration':
            return _deliver(run, cfg, state, session_id, 'iteration', relative)
        elif operation == 'result':
            if request_id:
                request = records.get(request_id)
                if not request or request['kind'] != 'request':
                    raise ValueError('unknown request')
                if session(state, request['session_id'])['actor'] != current['actor']:
                    raise ValueError('private request belongs to another researcher')
                response = records.get(request_id + '-response')
                if response:
                    if response['payload']['evaluation'] is None:
                        return dict(request_id=request_id, status=response['payload']['status'],
                                    error=response['payload']['error'], response_registered=True)
                    evaluation_id = response['payload']['evaluation']['evaluation_id']
                else:
                    eid = request['payload']['evaluation_id']
                    path = state['evaluations'].get(eid)
                    status = c.read_json(c.contained(run, path))['status'] if path else 'queued'
                    return dict(request_id=request_id, status=status, response_registered=False)
            if not evaluation_id:
                raise ValueError('result requires request ID or evaluation ID')
            summary = visible_evidence(run, cfg, state, session_id, evaluation_id)
            value = dict(status=summary['status'], summary=summary)
            if details or case_id:
                rows = invoke(cfg, 'evaluation', evaluation.details, run_id, evaluation_id, case_id)['records']
                cid = summary['candidate_id']
                if cid != 'baseline':
                    owner = state['deliveries']['candidate'][cid]['manifest']['session_id']
                    if session(state, owner)['actor'] != current['actor']:
                        rows = [r.public_case(row) for row in rows]
                value['records'] = rows
            return value
        elif operation == 'findings':
            findings = [v for v in records.values() if v['kind'] == 'finding']
            if request_id:
                findings = [v for v in findings if v['record_id'] == request_id]
                if not findings:
                    raise ValueError('unknown published finding')
                return findings[0]
            # An index first; full claims and evidence only on explicit read.
            return {'findings': [dict(id=v['record_id'], session_id=v['session_id'],
                type=v['payload']['author_claim']['type'],
                claim=v['payload']['author_claim']['claim'][:240],
                evidence_ids=[e['evaluation_id'] for e in v['payload']['trusted_evidence']],
                candidate_id=(v['payload']['candidate'] or {}).get('candidate_id')) for v in findings]}
        else:
            raise ValueError('unknown researcher operation')
    return r.process(run_id, request_id, session_id=session_id)
