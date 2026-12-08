"""collaborative research admission and immutable module-owned notes/findings/requests, not a model loop."""
import datetime as dt
import fcntl
import hashlib
import json

from anysolvers.core import common as c
from anysolvers.core.module_runtime import dependency, invoke, output_schema
from anysolvers.evaluation import measurements as evaluation
from anysolvers.research import journal, sessions as base, timing
from anysolvers.research.budgets import actor_evaluation_counts, check_evaluation_budget, remaining
from anysolvers.research.sessions import seal_start, starting_content, verify_start
from anysolvers.results import iterations, reports
from anysolvers.run.state import exchange_records as records


def audit(run, cfg, state):
    if (not cfg['modules']['selections']['capabilities'].get('researcher_authored') or
            not cfg['modules']['evaluation']['capabilities'].get('short_state_transactions')):
        raise ValueError('collaborative research requires compatible researcher-authored selections and session evaluation')
    result = {}
    for key, ref in records(state).items():
        path = c.contained(run, ref['path'])
        if c.sha(path) != ref['sha']:
            raise ValueError('sealed collaborative research record changed: ' + key)
        data = c.read_json(path)
        if data['run_id'] != cfg['run_id'] or data['record_id'] != key:
            raise ValueError('collaborative research record identity mismatch')
        result[key] = data
    for key, data in result.items():
        if data['kind'] == 'response':
            request = result.get(data['payload'].get('request_id'))
            if (not request or request['kind'] != 'request' or key != request['record_id']+'-response'
                    or data['session_id'] != request['session_id']):
                raise ValueError('response does not belong to its request/session')
        elif key.endswith('-response'):
            raise ValueError('reserved response ID used by a non-response record')
    for session in state['sessions']:
        verify_start(run, state, session)
        expected = {}
        for key, request in result.items():
            if request['kind'] == 'request' and request['session_id'] == session['session_id']:
                response = result.get(key + '-response')
                expected[key] = {'started_at': request['at'],
                                 'finished_at': response['at'] if response else None}
        if session.get('evaluation_waits', {}) != expected:
            raise ValueError('evaluation timing differs from sealed request/response records')
    journal.audit(run, cfg, state)
    if state.get('extensions', {}).get('selection_reports'):
        invoke(cfg, 'selections', reports.report_audit, run, cfg, state)
    return result


def active(state, sid):
    sessions = [s for s in state['sessions'] if s['session_id'] == sid]
    if len(sessions) != 1 or sessions[0]['status'] != 'active' or state.get('selection'):
        raise ValueError('a unique active research session is required')
    return sessions[0]


def _admit(cfg, state, sid, now=None):
    session = active(state, sid)
    now = now or c.utc()
    timing = base.research_time(cfg, session, now)
    if not timing['activated']:
        raise ValueError('research session must be activated after native spawn')
    if timing['pending_preflight_ids']:
        raise ValueError('pending evaluation preflight requires reconciliation')
    if ((dt.datetime.fromisoformat(now) - dt.datetime.fromisoformat(cfg['created_at'])).total_seconds()
            >= cfg['budgets']['run_wall_s'] or timing['exhausted']):
        raise ValueError('research admission deadline reached')
    return session


def admit(cfg, state, session_id):
    """Evaluation calls the bound research method's admission policy."""
    audit(c.run_path(cfg['run_id']), cfg, state)
    return _admit(cfg, state, session_id)


def begin_preflight(run, cfg, state, sid, request_id):
    """Open a tool-owned wait before environment checking, without reserving a call."""
    now = c.utc()
    session = _admit(cfg, state, sid, now)
    token = timing.open_preflight(session, request_id, now)
    c.save_state(run, state)
    return token


def finish_preflight(run_id, sid, token):
    with c.mutation(c.run_path(run_id), wait=True):
        run, cfg, state = c.load_run(run_id)
        session = active(state, sid)
        if timing.close_preflight(cfg, session, token, c.utc()):
            c.save_state(run, state)


def _put(run, cfg, state, kind, rid, sid, payload):
    at = c.utc()
    session = _admit(cfg, state, sid, at) if kind == 'request' else active(state, sid)
    record = dict(schema_version=1, run_id=cfg['run_id'], record_id=rid, kind=kind,
                  session_id=sid, at=at, payload=payload)
    journal.publish(run, cfg, state, session, record)
    return record


def reconcile(run, cfg, state, cancel_request=None):
    """Coordinator-only metadata recovery. Never starts an evaluation or native agent."""
    recovered = journal.reconcile(run, cfg, state)
    records = audit(run, cfg, state)
    if cancel_request is not None:
        request = records.get(c.identifier(cancel_request))
        if not request or request['kind'] != 'request':
            raise ValueError('unknown evaluation request: ' + cancel_request)
        response = records.get(cancel_request + '-response')
        eid = request['payload']['evaluation_id']
        if response:
            if response['payload'].get('status') != 'not_started':
                raise ValueError('evaluation request already completed: ' + cancel_request)
        else:
            if timing.request_busy(run, cancel_request):
                raise ValueError('evaluation request is active: ' + cancel_request)
            if (not _unstarted(run, cfg, state, eid)
                    or invoke(cfg, 'evaluation', evaluation.evaluation_active, run, eid)):
                raise ValueError('evaluation already started; recover the original evaluation: ' + eid)
            _not_started(run, cfg, state, request, 'cancelled by coordinator before execution')
    closed = []
    now = c.utc()
    for session in state['sessions']:
        if session['status'] == 'active':
            closed.extend(base.close_orphan_preflights(run, cfg, session, now))
    if closed:
        c.save_state(run, state)
    return dict(recovered_records=recovered, closed_preflight_ids=closed,
                cancelled_request=cancel_request, execution_started=False)


def _development(run, cfg, state, eid):
    s = invoke(cfg, 'selections', iterations.evidence, run, state, eid)
    return {k: s[k] for k in ('evaluation_id', 'candidate_id', 'source_sha', 'dataset_id',
                              'dataset_purpose', 'status', 'all_valid', 'score', 'probe',
                              'valid_cases', 'total_cases', 'infrastructure_error', 'cleanup_confirmed')}


def public_case(row):
    """Publish measured case outcomes. Solver streams can contain private Python source."""
    public = {k: row[k] for k in ('case_id', 'type', 'at') if k in row}
    if row['type'] == 'result':
        public['result'] = {k: row['result'][k] for k in (
            'score', 'valid', 'infrastructure_error', 'cleanup_confirmed', 'wall_s', 'queue_wait_s'
        ) if k in row['result']}
    return public


def _case_file(run, cfg, state, eid, existing):
    revision = state['evaluation_hashes'][eid]['summary_sha']
    if existing and existing['revision'] == revision:
        if c.sha(c.contained(run, existing['path'])) != existing['sha']:
            raise ValueError('published case results changed: ' + eid)
        return existing
    rows = invoke(cfg, 'evaluation', evaluation.details, cfg['run_id'], eid)['records']
    data = ''.join(json.dumps(public_case(row), separators=(',', ':'), allow_nan=False) + '\n'
                   for row in rows).encode()
    digest = hashlib.sha256(data).hexdigest()
    relative = 'research/exchange/cases/' + digest + '.jsonl'
    path = c.contained(run, relative)
    if path.exists():
        if c.sha(path) != digest:
            raise ValueError('published case results changed: ' + eid)
    else:
        c.atomic_write(path, data)
    return dict(path=relative, sha=digest, revision=revision)


def _candidate(state, cid):
    if cid not in state['deliveries']['candidate']:
        raise ValueError('unknown candidate')
    rec = state['deliveries']['candidate'][cid]
    return dict(candidate_id=cid, source_file=rec['manifest']['source_file'],
                source_sha=rec['files'][rec['manifest']['source_file']])


def _notebook(all_records, sid):
    found = [x for x in all_records.values() if x['kind'] == 'notebook' and x['session_id'] == sid]
    return found[-1] if found else None


def begin_session(run, cfg, state, actor, role, idea_id=None, iteration_id=None, now=None):
    all_records = audit(run, cfg, state)
    previous = [s for s in state['sessions'] if s['actor'] == actor]
    note = None
    if previous:
        note = _notebook(all_records, previous[-1]['session_id'])
        if note is None:
            raise ValueError('fresh-context continuation requires a previous notebook')
        if note['payload']['next_iteration_id'] != iteration_id:
            raise ValueError('continuation must use the researcher notebook iteration')
    session = base.prepare_session(run, cfg, state, actor, role, idea_id, iteration_id, now)
    session['resume_notebook'] = None if note is None else records(state)[note['record_id']]
    session['context_policy'] = 'fresh-native-session-with-notebook'
    c.contained(run, 'research/drafts/' + session['session_id']).mkdir(parents=True, exist_ok=True)
    c.contained(run, 'research/inbox').mkdir(parents=True, exist_ok=True)
    seal_start(run, state, session)
    base.commit_session(run, state, session)
    c.event(run, 'exchange-session-inputs', session_id=session['session_id'], notebook=session['resume_notebook'])
    return base.with_workspace(run, cfg, state, session)


def activate_session(run, cfg, state, actor, native_id, now=None):
    audit(run, cfg, state)
    return base.with_workspace(run, cfg, state, base.activate_session(run, cfg, state, actor, native_id, now))


def resume_session(run, cfg, state, actor, native_id, stopped_at=None):
    session = base.resume_session(run, cfg, state, actor, native_id, stopped_at)
    return base.with_workspace(run, cfg, state, session)


def end_session(run, cfg, state, actor, status, native_id=None, now=None):
    all_records = audit(run, cfg, state)
    candidates = [s for s in state['sessions'] if s['actor'] == actor and s['status'] == 'active']
    if len(candidates) != 1:
        raise ValueError('no unique active session')
    sid = candidates[0]['session_id']
    if status == 'completed' and _notebook(all_records, sid) is None:
        raise ValueError('completed collaborative research sessions must checkpoint a notebook')
    pending = [k for k, v in all_records.items() if v['kind'] == 'request' and v['session_id'] == sid
               and k + '-response' not in all_records]
    if pending:
        raise ValueError('pending requests require reconciliation: ' + ','.join(pending))
    if native_id and any(s['session_id'] != sid and s.get('native_id') == native_id for s in state['sessions']):
        raise ValueError('collaborative research continuation must use a fresh native session')
    return base.end_session(run, cfg, state, actor, status, native_id, now)


def validate_candidate(cfg, state, data, all_records):
    session = _admit(cfg, state, data['session_id'])
    if data['task_id'] != cfg['task']['task_id'] or data['candidate_id'] == 'baseline':
        raise ValueError('task mismatch or reserved candidate ID')
    parent = data['parent_id']
    if parent is not None:
        rec = state['deliveries']['candidate'].get(parent)
        if not rec:
            raise ValueError('unknown parent candidate')
        owner = next(s for s in state['sessions'] if s['session_id'] == rec['manifest']['session_id'])
        if owner['actor'] != session['actor'] and not any(
            r['kind'] == 'reuse' and r['session_id'] == session['session_id']
            and r['payload']['candidate']['candidate_id'] == parent for r in all_records.values()):
            raise ValueError('cross-actor parent requires a published finding and reuse record')


def validate_delivery(run, cfg, state, data, add, entry):
    validate_candidate(cfg, state, data, audit(run, cfg, state))
    source = add(data['source_file'])
    if data['schema_version'] == 1:
        if source.stat().st_size > 65536:
            raise ValueError('source too large')
        return
    from anysolvers.core.ledger import validate_descriptor
    prefix = 'research/candidates/' + data['candidate_id']
    if data['source_file'] != prefix + '/program.json':
        raise ValueError('command candidates must have their own program.json')
    descriptor = c.read_json(source)
    validate_descriptor(descriptor)
    for name, info in descriptor['files'].items():
        path = add(prefix + '/files/' + name)
        if c.sha(path) != info['sha'] or bool(path.stat().st_mode & 0o111) != info['executable']:
            raise ValueError('program file differs from its descriptor: ' + name)


def _draft(run, cfg, kind, relative, sid):
    path = c.contained(run, relative)
    if not path.is_relative_to(run / 'research/inbox') or path.stat().st_size > 32768:
        raise ValueError('small request drafts must live under research/inbox')
    data = c.read_json(path)
    if isinstance(data, dict):
        data.setdefault('session_id', sid)
    c.validate_schema(output_schema(cfg['modules']['research'], kind), data)
    if data['session_id'] != sid:
        raise ValueError('draft author differs from active session')
    return data


def exchange(run_id, operation, session_id=None, relative=None, request_id=None, wiki_query=None):
    if operation == 'process':
        return process(run_id, request_id)
    run = c.run_path(run_id)
    with c.mutation(run, wait=True):
        run, cfg, state = c.load_run(run_id)
        all_records = audit(run, cfg, state)
        if operation == 'audit':
            pending = [k for k, r in all_records.items() if r['kind'] == 'request' and k+'-response' not in all_records]
            return dict(ok=True, records=len(all_records), pending_requests=pending)
        session = active(state, session_id)
        if operation in ('context', 'workspace'):
            # Private notes stay with their author. Public findings are same-batch only.
            options = {'wiki_query': wiki_query} if wiki_query else {}
            evidence = invoke(cfg, 'selections', iterations.context, run, cfg, state, session['actor'], **options)
            notes = [r for r in all_records.values() if r['kind'] == 'notebook'
                     and r['payload']['actor'] == session['actor']]
            if operation == 'workspace':
                # Return only paths the researcher may read directly on this host.
                refs = records(state)
                datasets = state['deliveries']['dataset']
                own = {item['session_id'] for item in state['sessions'] if item['actor'] == session['actor']}
                own_candidates = {cid for cid, ref in state['deliveries']['candidate'].items()
                                  if ref['manifest']['session_id'] in own}
                evaluations, published_cases = {}, {}
                case_files = {eid: ref for rec in all_records.values() if rec['kind'] == 'finding'
                              for eid, ref in rec['payload'].get('case_files', {}).items()}
                for item in evidence['evaluations']:
                    eid = item['evaluation_id']
                    path = state['evaluations'][eid]
                    if item['candidate_id'] in own_candidates or item['candidate_id'] == 'baseline':
                        evaluations[eid] = path
                    else:
                        # Published metrics need not publish the source path in the raw summary.
                        published_cases[eid] = _case_file(run, cfg, state, eid, case_files.get(eid))['path']
                selections = cfg['modules']['selections']
                view = dict(
                    run_directory=str(run), session_id=session_id,
                    task=str(c.workspace_file(cfg['task']['files']['description_file']['path'])),
                    iteration_schema=str(dependency(selections, selections['contracts']['iteration'])),
                    drafts='research/drafts/' + session_id,
                    starting_idea=session['starting_idea']['path'],
                    notebook=refs[notes[-1]['record_id']]['path'] if notes else None,
                    development_sets={key: str(c.contained(c.delivery_root(run, rec), rec['manifest_path']))
                                      for key, rec in datasets.items()
                                      if rec['manifest']['purpose'] in ('anchor', 'challenge')},
                    evaluations=evaluations, published_cases=published_cases,
                    findings={key: ref['path'] for key, ref in refs.items() if ref['kind'] == 'finding'},
                    remaining_s=int(base.research_time(cfg, session)['remaining_s']),
                    remaining_evaluations=remaining(cfg, state, all_records, session['actor']),
                )
                if 'researcher' in session:
                    view['researcher'] = session['researcher']
                if 'wiki_suggestions' in evidence:
                    view['wiki_suggestions'] = evidence['wiki_suggestions']
                anchor = next((r for r in datasets.values() if r['manifest']['purpose'] == 'anchor'), None)
                if anchor and 'compact_environment' in anchor:
                    view['references'] = str(c.delivery_root(run, anchor) / 'know')
                return view
            return dict(session=session, latest_notebook=notes[-1] if notes else None,
                        finding_ids=[r['record_id'] for r in all_records.values() if r['kind']=='finding'],
                        development=evidence, remaining_evaluations=remaining(cfg, state, all_records, session['actor']),
                        research_time=base.research_time(cfg, session))
        data = _draft(run, cfg, operation, relative, session_id)
        rid = data['id']
        if rid in all_records:
            record = all_records[rid]
            kind = 'finding' if operation == 'share' else operation
            original = record['payload'].get('author_claim', record['payload'])
            if record['kind'] != kind or record['session_id'] != session_id or any(original.get(k) != v for k,v in data.items()):
                raise ValueError('record ID belongs to a different request')
            return record
        from anysolvers.research.client import visible_evidence
        if operation == 'notebook':
            for eid in data['evidence_ids']:
                visible_evidence(run, cfg, state, session_id, eid, all_records)
            if data['candidate_id']:
                cid = data['candidate_id']
                _candidate(state, cid)
                owner = state['deliveries']['candidate'][cid]['manifest']['session_id']
                if next(s for s in state['sessions'] if s['session_id'] == owner)['actor'] != session['actor']:
                    raise ValueError('notebook candidate must belong to its actor')
            nxt = data['next_iteration_id']
            if nxt and (nxt not in state['deliveries']['iteration'] or
                        state['deliveries']['iteration'][nxt]['manifest']['author_session'] != session_id):
                raise ValueError('next iteration must be authored by this researcher session')
            return _put(run, cfg, state, 'notebook', rid, session_id, {**data, 'actor':session['actor']})
        if operation == 'share':
            metrics = [visible_evidence(run, cfg, state, session_id, e, all_records) for e in data['evidence_ids']]
            if data['type'] == 'result' and not metrics:
                raise ValueError('result findings require trusted development evidence')
            candidate = _candidate(state, data['candidate_id']) if data['candidate_id'] else None
            if candidate:
                owner = state['deliveries']['candidate'][candidate['candidate_id']]['manifest']['session_id']
                owned = any(s['session_id'] == owner and s['actor'] == session['actor']
                            for s in state['sessions'])
                published = any(r['kind'] == 'finding' and r['payload']['candidate'] == candidate
                                for r in all_records.values())
                if not owned and not published:
                    raise ValueError('cannot publish another researcher’s private source')
            if candidate and not any(s['candidate_id'] == candidate['candidate_id'] for s in metrics):
                raise ValueError('shared source must have linked development evidence')
            for parent in data['parent_findings']:
                if parent not in all_records or all_records[parent]['kind'] != 'finding':
                    raise ValueError('unknown parent finding')
            case_files = {eid: _case_file(run, cfg, state, eid, None) for eid in data['evidence_ids']}
            return _put(run, cfg, state, 'finding', rid, session_id,
                        dict(author_claim=data, trusted_evidence=metrics, candidate=candidate, case_files=case_files))
        if operation == 'reuse':
            _admit(cfg, state, session_id)
            finding = all_records.get(data['finding_id'])
            if not finding or finding['kind'] != 'finding' or not finding['payload']['candidate']:
                raise ValueError('reuse needs a same-run finding with a source snapshot')
            candidate = _candidate(state, finding['payload']['candidate']['candidate_id'])
            if candidate != finding['payload']['candidate']:
                raise ValueError('published source binding changed')
            return _put(run, cfg, state, 'reuse', rid, session_id, {**data, 'candidate':candidate})
        if operation == 'request':
            return reserve(run, cfg, state, session_id, data)
        raise ValueError('unknown collaborative research operation')


def reserve(run, cfg, state, sid, data):
    """Called under the short metadata lock. Queued requests reserve budget atomically."""
    c.validate_schema(output_schema(cfg['modules']['research'], 'request'), data)
    session = _admit(cfg, state, sid)
    all_records = audit(run, cfg, state)
    cid = data['candidate_id']; _candidate(state, cid)
    if data['session_id'] != sid or state['deliveries']['candidate'][cid]['manifest']['session_id'] != sid:
        raise ValueError('requests require a candidate from the requesting session')
    dataset = state['deliveries']['dataset'].get(data['dataset_id'])
    if not dataset or dataset['manifest']['purpose'] not in ('anchor','challenge'):
        raise ValueError('research requests permit development datasets only')
    if any(r['kind']=='request' and r['session_id']==sid and k+'-response' not in all_records for k,r in all_records.items()):
        raise ValueError('resolve the existing request before admitting another')
    if len(data['id']) > 54:
        raise ValueError('request ID must leave room for response suffix')
    if data['evaluation_id'] in state['evaluations']:
        raise ValueError('new requests require an unused evaluation ID')
    if any(r['kind']=='request' and r['payload']['evaluation_id']==data['evaluation_id'] for r in all_records.values()):
        raise ValueError('evaluation ID already reserved by a request')
    check_evaluation_budget(cfg, state, all_records, session['actor'])
    if data['probe']:
        pending = sum(r['kind']=='request' and r['payload']['probe'] and k+'-response' not in all_records
                      and r['payload']['evaluation_id'] not in state['evaluations'] for k,r in all_records.items())
        used = sum(bool(c.read_json(c.contained(run,p))['probe']) for p in state['evaluations'].values())
        if pending+used >= cfg['budgets']['probe_calls']:
            raise ValueError('probe_calls budget exhausted or reserved')
    return _put(run,cfg,state,'request',data['id'],sid,data)


def process(run_id, request_id, session_id=None):
    """The researcher calls this in its own tool process; duplicate calls cannot replay."""
    c.identifier(request_id)
    run = c.run_path(run_id)
    locks = run/'research/.requests'
    locks.mkdir(exist_ok=True)
    with (locks/(request_id+'.lock')).open('a+') as lease:
        fcntl.flock(lease, fcntl.LOCK_EX)
        return _process(run_id, request_id, session_id)


def _process(run_id, request_id, session_id):
    run = c.run_path(run_id)
    with c.mutation(run, wait=True):
        run, cfg, state = c.load_run(run_id)
        all_records = audit(run, cfg, state)
        request = all_records.get(request_id)
        if not request or request['kind'] != 'request':
            raise ValueError('unknown evaluation request')
        if session_id is not None and request['session_id'] != session_id:
            raise ValueError('request author differs from caller session')
        if request_id + '-response' in all_records:
            return all_records[request_id+'-response']
        data = request['payload']
        if data['evaluation_id'] in state.get('evaluation_hashes', {}):
            # A process may stop after sealing the result but before recording its
            # response. Recover the existing evidence even after admission closes.
            summary = _development(run, cfg, state, data['evaluation_id'])
            if (summary['candidate_id'] != data['candidate_id'] or summary['dataset_id'] != data['dataset_id']
                    or summary['probe'] != data['probe']):
                raise ValueError('sealed evaluation differs from its pending request')
            payload = dict(request_id=request_id, evaluation=summary, cached=True,
                           summary_file=state['evaluations'][data['evaluation_id']])
            return _put(run, cfg, state, 'response', request_id+'-response', request['session_id'], payload)
        if ((dt.datetime.fromisoformat(c.utc()) - dt.datetime.fromisoformat(cfg['created_at'])).total_seconds()
                >= cfg['budgets']['run_wall_s'] and _unstarted(run, cfg, state, data['evaluation_id'])):
            return _not_started(run, cfg, state, request, 'run_wall_s admission deadline reached')
        _admit(cfg, state, request['session_id'])
    # Only fixed trusted code computes scores. Caller is the researcher, not a relay.
    try:
        result = invoke(cfg, 'evaluation', evaluation.evaluate, run_id, data['candidate_id'], data['dataset_id'],
                        data['evaluation_id'], data['probe'], research_session=request['session_id'])
    except Exception as exc:
        # A trusted explicit denial is different from an interrupted/unknown attempt.
        if getattr(exc, 'evaluation_not_started', False) is not True:
            raise
        with c.mutation(run, wait=True):
            run, cfg, state = c.load_run(run_id)
            all_records = audit(run, cfg, state)
            if not _unstarted(run, cfg, state, data['evaluation_id']):
                raise
            return _not_started(run, cfg, state, all_records[request_id], str(exc))
    with c.mutation(run, wait=True):
        run, cfg, state = c.load_run(run_id)
        all_records = audit(run, cfg, state)
        if request_id + '-response' in all_records:
            return all_records[request_id+'-response']
        payload = dict(request_id=request_id, evaluation=_development(run, cfg, state, result['evaluation_id']),
                       cached=bool(result.get('cached')), summary_file=state['evaluations'][result['evaluation_id']])
        return _put(run, cfg, state, 'response', request_id+'-response', request['session_id'], payload)


def _unstarted(run, cfg, state, evaluation_id):
    directory = c.contained(run, c.output_relative(cfg['run_id'], 'evaluation', evaluation_id))
    return evaluation_id not in state['evaluations'] and not directory.exists()


def _not_started(run, cfg, state, request, error):
    rid = request['record_id']
    return _put(run, cfg, state, 'response', rid+'-response', request['session_id'],
                dict(request_id=rid, evaluation=None, status='not_started',
                     error=error[:1000], cached=False, summary_file=None))
