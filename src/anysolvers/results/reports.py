"""Round records derived from sealed development measurements and the closing checkpoint."""
from anysolvers.run.state import exchange_records
from anysolvers.core import common as c, ledger
from anysolvers.core.module_runtime import output_schema
from anysolvers.results import evidence as base


def _refs(state):
    return state.get('extensions', {}).get('selection_reports', {})


def _session(state, sid):
    matches = [s for s in state['sessions'] if s['session_id'] == sid]
    if len(matches) != 1 or matches[0]['status'] not in ('completed', 'failed'):
        raise ValueError('method report requires a settled researcher session')
    return matches[0]


def _selected(run, state, sid):
    """The last sealed checkpoint chooses the round outcome, never a score sort."""
    session = _session(state, sid)
    notes = []
    for rid, ref in exchange_records(state).items():
        if ref['kind'] != 'notebook':
            continue
        path = c.contained(run, ref['path'])
        if c.sha(path) != ref['sha']:
            raise ValueError('sealed checkpoint changed')
        note = c.read_json(path)
        if note['session_id'] == sid:
            if note['record_id'] != rid or note['payload']['actor'] != session['actor']:
                raise ValueError('checkpoint identity differs from report session')
            notes.append((note, dict(record_id=rid, path=ref['path'], sha=ref['sha'])))
    if not notes:
        if session['status'] == 'completed':
            raise ValueError('completed session needs a sealed final checkpoint')
        return None, None, None
    note, checkpoint = notes[-1]
    cid = note['payload']['candidate_id']
    if cid is None:
        return checkpoint, None, None
    rec = state['deliveries']['candidate'].get(cid)
    if rec is None:
        raise ValueError('checkpoint references an unknown final candidate')
    owners = [s for s in state['sessions'] if s['session_id'] == rec['manifest']['session_id']]
    if (len(owners) != 1 or owners[0]['actor'] != session['actor']
            or owners[0]['generation'] > session['generation']):
        raise ValueError('final candidate must belong to this actor in this or an earlier round')
    return checkpoint, cid, rec


def _facts(run, cfg, state, sid):
    session = _session(state, sid)
    checkpoint, cid, rec = _selected(run, state, sid)
    evaluations = []
    for eid in sorted(state['evaluations']):
        if eid in state.get('stale_evaluations', []) or eid not in state.get('evaluation_hashes', {}):
            continue
        summary = base._summary(run, state, eid)
        # Terminal results must never enter or change research reports.
        if not base._development(state, summary) or cid is None or summary['candidate_id'] != cid:
            continue
        summary = base._research_evidence(run, state, eid)
        keys = ('evaluation_id', 'dataset_id', 'dataset_purpose', 'status', 'probe',
                'score', 'all_valid', 'valid_cases', 'total_cases', 'completed_cases',
                'infrastructure_error', 'cleanup_confirmed', 'error')
        measured = (summary['status'] == 'completed' and summary['all_valid']
                    and not summary['infrastructure_error'] and summary['cleanup_confirmed'])
        evaluations.append({
            **base._pick(summary, keys), 'result_kind': 'measured' if measured else 'diagnostic',
            'summary_path': state['evaluations'][eid],
            'evidence_hashes': state['evaluation_hashes'][eid]})
    candidate = None
    if rec is not None:
        source = rec['manifest']['source_file']
        path = c.contained(run, source)
        if rec['manifest'].get('entrypoint') == 'command':
            ledger.command_source(path, rec['files'][source])
        elif c.sha(path) != rec['files'][source]:
            raise ValueError('method report candidate source changed')
        candidate = dict(candidate_id=cid, source_file=source, source_sha=rec['files'][source],
                         source_session_id=rec['manifest']['session_id'], evaluations=evaluations,
                         evaluation_status='evaluated' if evaluations else 'not_evaluated')
    return dict(schema_version=2, session_id=sid, actor=session['actor'],
                generation=session['generation'], starting_idea=base._pick(session['starting_idea'], ('path','sha','idea_id')),
                checkpoint=checkpoint, outcome='sealed_method' if cid else 'no_sealed_method',
                objective=cfg['task']['objective'], candidate=candidate)


def report_audit(run, cfg, state):
    for sid, ref in _refs(state).items():
        path = c.contained(run, ref['path'])
        if c.sha(path) != ref['sha']:
            raise ValueError('sealed method report changed')
        data = c.read_json(path)
        # Verify the report against the versions available when it was sealed.
        recorded = (data['facts']['candidate'] or {}).get('evaluations', [])
        snapshot = dict(state, evaluations={}, evaluation_hashes={}, stale_evaluations=[])
        for result in recorded:
            eid = result['evaluation_id']
            snapshot['evaluations'][eid] = result['summary_path']
            snapshot['evaluation_hashes'][eid] = result['evidence_hashes']
        if data['facts'] != _facts(run, cfg, snapshot, sid):
            raise ValueError('method report evidence or session binding changed')
        prose = _prose(run, ref, data)
        if prose is not None:
            c.validate_schema(output_schema(cfg['modules']['selections'], 'method_report'), prose)
            _complete(run, state, sid, prose)
    return dict(reports=len(_refs(state)))


def pending_reports(run, cfg, state, actor=None):
    report_audit(run, cfg, state)
    return [dict(session_id=s['session_id'], actor=s['actor'], generation=s['generation'],
                 candidate_id=_selected(run, state, s['session_id'])[1])
            for s in state['sessions'] if s['status'] in ('completed', 'failed')
            and (actor is None or s['actor'] == actor) and s['session_id'] not in _refs(state)]


def report_context(run, cfg, state, target_session):
    base._open_research(state)
    report_audit(run, cfg, state)
    ref = _refs(state).get(target_session)
    facts = (c.read_json(c.contained(run, ref['path']))['facts'] if ref
             else _facts(run, cfg, state, target_session))
    candidate = facts['candidate']
    source = None
    if candidate:
        cid = candidate['candidate_id']
        path = c.contained(run, candidate['source_file'])
        if state['deliveries']['candidate'][cid]['manifest'].get('entrypoint') == 'command':
            program = ledger.command_source(path, candidate['source_sha'])
            source = dict(candidate_id=cid, argv=program['argv'],
                          files_root=str((path.parent / 'files').relative_to(run)), files=program['files'])
        else:
            source = dict(candidate_id=cid, source=path.read_text())
    return dict(facts=facts, source=source,
                report_schema=output_schema(cfg['modules']['selections'], 'method_report'),
                instructions='For a command, read the listed source files under files_root in the batch. '
                'Describe the checkpoint candidate from its sealed source, including inputs, '
                'algorithm, outputs and limitations. Scores come from its development measurements. '
                'A checkpoint without a candidate has candidate=null.')


def _complete(run, state, sid, data):
    cid = _selected(run, state, sid)[1]
    reported = data['candidate']
    if (reported is None) != (cid is None) or (reported is not None and reported['candidate_id'] != cid):
        raise ValueError('method report must describe only the final checkpoint candidate')


def _prose(run, ref, report):
    annotation = ref.get('description')
    if annotation:
        path = c.contained(run, annotation['path'])
        if c.sha(path) != annotation['sha']:
            raise ValueError('sealed method description changed')
        return c.read_json(path)
    return report.get('prose')  # Original reports stored prose inline.


def record_round(run, cfg, state, sid):
    """Bind the closing checkpoint to measurements in the session-close transaction."""
    existing = _refs(state).get(sid)
    if existing:
        return existing
    facts = _facts(run, cfg, state, sid)
    relative = 'research/reports/' + sid + '.json'
    path = c.contained(run, relative)
    data = {'facts': facts}
    if path.exists():
        if c.read_json(path) != data:
            raise ValueError('unregistered round record differs; reconcile before retrying')
    else:
        c.write_json(path, data)
    ref = dict(path=relative, sha=c.sha(path))
    state.setdefault('extensions', {}).setdefault('selection_reports', {})[sid] = ref
    return ref


def report_submit(run, cfg, state, target_session, data):
    """Optionally attach an immutable human-readable description to a round."""
    base._open_research(state)
    report_audit(run, cfg, state)
    c.validate_schema(output_schema(cfg['modules']['selections'], 'method_report'), data)
    _complete(run, state, target_session, data)
    ref = record_round(run, cfg, state, target_session)
    previous = _prose(run, ref, c.read_json(c.contained(run, ref['path'])))
    if previous is not None:
        if data != previous:
            raise ValueError('sealed method description cannot be changed')
        return dict(**ref, cached=True)
    relative = 'research/reports/' + target_session + '.method.json'
    path = c.contained(run, relative)
    if path.exists() and c.read_json(path) != data:
        raise ValueError('unregistered method description differs; reconcile before retrying')
    c.write_json(path, data)
    ref['description'] = dict(path=relative, sha=c.sha(path))
    c.save_state(run, state)
    c.event(run, 'selection-method-description', session_id=target_session, **ref)
    return dict(**ref, cached=False)
