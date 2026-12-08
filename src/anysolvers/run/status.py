"""Read a batch's current rounds, pending work, remaining budgets and final progress."""
import argparse
from collections import Counter
import datetime as dt
import fcntl
import json
import os
import yaml

from anysolvers.evaluation import ssh
from anysolvers.benchmark import layout
from anysolvers.research.budgets import actor_evaluation_counts
from anysolvers.research.sessions import research_time
from anysolvers.core import common as c
from anysolvers.evaluation import measurements as evaluation
from anysolvers.research import runtime as research_impl
from anysolvers.core.module_runtime import invoke


def _quota(limit, used, reserved=0):
    remaining = None if limit is None else max(0, limit - used - reserved)
    return dict(limit=limit, used=used, reserved=reserved, remaining=remaining)


def _researchers(cfg, state, records, now):
    latest = {s['actor']: s for s in state['sessions']}
    notebooks = {r['session_id']: r['payload'] for r in records.values() if r['kind'] == 'notebook'}
    result = []
    roster = cfg.get('researchers', {})
    for actor in sorted(roster.keys() | latest.keys()):
        assignment = roster.get(actor)
        session = latest.get(actor)
        rounds = assignment['rounds'] if assignment else cfg['budgets']['rounds_per_researcher']
        if session:
            sid = session['session_id']
            clock = session.get('research_time') or research_time(cfg, session, session.get('finished_at') or now)
            status = session['status']
            if status == 'active' and not clock['activated']:
                status = 'awaiting_activation'
            row = dict(actor=actor, round=session['generation'], session_id=sid, native_id=session.get('native_id'),
                       status=status, remaining_research_s=round(clock['remaining_s'], 2),
                       remaining_rounds=max(0, rounds - session['generation']),
                       pending_preflights=clock['pending_preflight_ids'],
                       next_iteration=notebooks.get(sid, {}).get('next_iteration_id'))
        else:
            row = dict(actor=actor, round=0, session_id=None, native_id=None, status='not_started',
                       remaining_research_s=assignment['session_wall_s'], remaining_rounds=rounds,
                       pending_preflights=[], next_iteration=None)
        if roster:
            row['assignment'] = assignment
            used, reserved = actor_evaluation_counts(state, records, actor)
            limit = assignment['evaluation_calls'] if assignment else 0
            row['evaluation_calls'] = _quota(limit, used, reserved)
            if assignment is None:
                row['remaining_rounds'] = 0
            if session and session.get('researcher') and session['researcher'] != assignment:
                row['session_assignment'] = session['researcher']
        result.append(row)
    return result


def _evaluations(run, cfg, state):
    result = {}
    for eid, path in state['evaluations'].items():
        row = c.read_json(c.contained(run, path))
        if row['evaluation_id'] != eid:
            raise ValueError('evaluation ID mismatch: ' + eid)
        status = row['status']
        if eid in state.get('stale_evaluations', []):
            status = 'requires_rescoring'
        elif status == 'running':
            if not invoke(cfg, 'evaluation', evaluation.evaluation_active, run, eid):
                status = 'requires_reconciliation'
        elif eid not in state.get('evaluation_hashes', {}) or row.get('infrastructure_error') or not row.get('cleanup_confirmed'):
            status = 'requires_reconciliation'
        result[eid] = {key: row.get(key) for key in ('evaluation_id', 'candidate_id', 'dataset_id',
                       'dataset_purpose', 'probe', 'execution', 'completed_cases', 'total_cases',
                       'all_valid', 'started_at')}
        result[eid]['score'] = row.get('score') if status == 'completed' else None
        result[eid].update(status=status, summary_file=path)
    return result


def _development(state, evaluations):
    deliveries = state['deliveries']
    ideas = [idea['idea_id'] for record in deliveries['ideas'].values() for idea in record['manifest']['ideas']]
    anchors = [d for d, record in deliveries['dataset'].items() if record['manifest']['purpose'] == 'anchor']
    baselines = [v for v in evaluations.values() if v['candidate_id'] == 'baseline'
                 and v['dataset_id'] in anchors and not v['probe']]
    # Prefer a usable baseline. If none is available, show the latest attempt and its status.
    baseline = max(baselines, key=lambda v: (v['status'] == 'completed' and bool(v['all_valid']),
                                             v['started_at'], v['evaluation_id']), default=None)
    return dict(idea_ids=sorted(ideas), anchor_datasets=sorted(anchors), baseline=baseline)


def _final(run, cfg, state, evaluations, selection):
    deliveries = state['deliveries']
    datasets = [key for key, rec in deliveries['dataset'].items() if rec['manifest']['purpose'] == 'final']
    measured = [v for v in evaluations.values() if v['dataset_purpose'] == 'final']
    passed = {(v['dataset_id'], v['candidate_id']) for v in measured if v['status'] == 'completed' and v['all_valid']}
    missing = []
    if cfg['final']['authorized'] and selection:
        missing = [dict(dataset_id=d, candidate_id=cid) for d in datasets
                   for cid in ('baseline', selection['candidate_id']) if (d, cid) not in passed]
    if selection is None:
        phase = 'research'
    elif selection['requires_rescoring']:
        phase = 'requires_rescoring'
    elif missing:
        phase = 'reported_with_gaps' if deliveries['report'] else 'awaiting_final_measurements'
    elif not deliveries['report']:
        phase = 'awaiting_report'
    else:
        phase = 'delivered'
    return dict(phase=phase, authorized=cfg['final']['authorized'], datasets=datasets, evaluations=measured,
                missing_valid_measurements=missing, reports=list(deliveries['report']),
                figures=list(deliveries['figure']))


def _successor(run, run_id, revision):
    """Find the existing child for this working revision without initializing it."""
    for child in sorted(run.parent.iterdir(), reverse=True):
        if not child.name.isascii() or not child.name.isdigit() or child == run:
            continue
        state_path = c.contained(run.parent, child.name + '/state.json')
        if state_path.is_file():
            existing = c.read_json(state_path)
            origin = existing.get('forked_from', {})
            if origin.get('run_id') == run_id and revision in (
                    origin['sha'], existing['configuration']['benchmark']['sha']):
                return run_id.split('/')[0] + '/' + child.name
    return None


def _changes(run, cfg, state):
    changes = dict(run_yaml=False, benchmark_files=[], successor_run=None, action='none')
    if 'accepted_run_document' in state:
        try:
            live = c.read_yaml(c.contained(run, 'run.yaml'))
            changes['run_yaml'] = c.digest(live) != state['configuration']['document_sha']
        except (OSError, TypeError, ValueError, yaml.YAMLError) as exc:
            changes.update(run_yaml=True, error=str(exc), action='review_run_yaml')
            return changes
    if changes['run_yaml']:
        changes['action'] = 'resume'
    if not state.get('benchmark_snapshot'):
        return changes

    origin = layout.package_root(cfg['benchmark']['path'])
    frozen = c.contained(c.ROOT, state['benchmark_snapshot'])
    try:
        live = layout.files(origin)
    except (OSError, ValueError) as exc:
        changes.update(error=str(exc), action='review_benchmark')
        return changes
    # An explicit --scorer replacement belongs to this batch. A subsequent edit in
    # the source scorer supersedes it, just as it does on resume.
    if live['env/evaluate.py'] == state.get('source_scorer_sha'):
        live['env/evaluate.py'] = c.sha(c.contained(frozen, 'env/evaluate.py'))
    revision = c.digest(live)
    if revision == cfg['benchmark']['sha']:
        return changes
    saved = layout.files(frozen)
    changed = sorted(key for key in saved.keys() | live.keys() if saved.get(key) != live.get(key))
    changes['benchmark_files'] = changed
    if changed:
        if any(not path.startswith('env/') for path in changed):
            changes['action'] = 'review_benchmark'
        else:
            changes['successor_run'] = _successor(run, cfg['run_id'], revision)
            changes['action'] = 'inspect_successor' if changes['successor_run'] else 'resume'
    return changes


def _snapshot(run_id):
    run = c.run_path(run_id)
    saved = c.read_json(c.contained(run, 'state.json'))
    document = saved.get('accepted_run_document')
    if document is None:
        document = c.read_yaml(c.contained(run, 'run.yaml'))
    if document.get('schema_version') not in (8, 9):
        # Older formats predate the research exchange. Keep the historical view and
        # avoid executing any handlers belonging to that configuration.
        from anysolvers.run.run import inspect
        return inspect(argparse.Namespace(run=run_id, command='status'))
    try:
        run, cfg, state = c.load_run(run_id, read_only=True, proposed=saved, use_accepted_document=True)
    except ValueError as exc:
        pins = saved.get('configuration', {}).get('_pins', {})
        if (str(exc).startswith('trusted runtime or task file ') and not saved.get('method')
                and not (run / 'method.json').exists() and 'src/anysolvers/core/builtins.py' not in pins):
            raise ValueError(f'{exc}. To adopt this version for the unpinned batch, run anysolv run resume {run_id}') from exc
        raise
    records = invoke(cfg, 'research', research_impl.audit, run, cfg, state)
    evaluations = _evaluations(run, cfg, state)
    pending = []
    for key, record in records.items():
        if record['kind'] != 'request' or key + '-response' in records:
            continue
        data = record['payload']
        eid = data['evaluation_id']
        pending.append(dict(request_id=key, session_id=record['session_id'], evaluation_id=eid,
                            dataset_id=data['dataset_id'], candidate_id=data['candidate_id'], probe=data['probe'],
                            evaluation_status=evaluations[eid]['status'] if eid in evaluations else 'reserved'))

    now = c.utc()
    elapsed = max(0, (dt.datetime.fromisoformat(now) - dt.datetime.fromisoformat(cfg['created_at'])).total_seconds())
    researchers = _researchers(cfg, state, records, now)
    reserved = [p for p in pending if p['evaluation_id'] not in evaluations]
    limits = cfg['budgets']
    roster = cfg.get('researchers')
    started = sum(row['round'] > 0 and (roster is None or row['actor'] in roster) for row in researchers)
    budgets = dict(researchers=_quota(limits['researchers'], started),
                   evaluation_calls=_quota(limits['evaluation_calls'], len(evaluations), len(reserved)),
                   probe_calls=_quota(limits['probe_calls'], sum(v['probe'] for v in evaluations.values()),
                                      sum(p['probe'] for p in reserved)),
                   run_wall_s=limits['run_wall_s'], remaining_run_wall_s=round(max(0, limits['run_wall_s'] - elapsed), 2))
    if roster is None:
        budgets.update(rounds_per_researcher=limits['rounds_per_researcher'], session_wall_s=limits['session_wall_s'])
    selection = state['selection']
    if selection:
        anchor = evaluations[selection['evaluation_id']]
        selection = dict(selection, score=anchor['score'] if anchor['status'] == 'completed' else None,
                         frozen_score=selection['score'], requires_rescoring=anchor['status'] == 'requires_rescoring')
    final = _final(run, cfg, state, evaluations, selection)
    return dict(run_id=run_id, historical_read_only=False, changes=_changes(run, cfg, state),
                **({'method': state['method']} if 'method' in state else {}),
                compute_target=ssh.target(cfg['compute'].get('target')),
                development=_development(state, evaluations), researchers=researchers, budgets=budgets, pending_requests=pending,
                evaluations=dict(total=len(evaluations), counts=dict(Counter(v['status'] for v in evaluations.values())),
                                 outstanding=[v for v in evaluations.values() if v['status'] not in ('completed', 'failed')]),
                selection=selection, final=final)


def status(run_id):
    # Share the existing metadata lock with writers. A newly initialized or
    # historical run may never have created it; a query must not create it either.
    lock = c.contained(c.run_path(run_id), '.mutation.lock')
    if not lock.exists():
        result = _snapshot(run_id)
        if not lock.exists():
            return result
    with lock.open('rb') as stream:
        fcntl.flock(stream, fcntl.LOCK_SH)
        return _snapshot(run_id)


def main(argv=None, *, prog=None):
    parser = argparse.ArgumentParser(prog=prog or 'anysolv status', description=__doc__)
    parser.add_argument('run', nargs='?', default=os.environ.get('ANYSOLVERS_RUN'),
                        help='numbered batch (defaults to ANYSOLVERS_RUN)')
    args = parser.parse_args(argv)
    if not args.run:
        parser.error('supply a batch ID or set ANYSOLVERS_RUN')
    try:
        result = status(args.run)
    except Exception as exc:
        parser.exit(1, f'anysolv status: {getattr(exc, "message", None) or exc}\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':'), allow_nan=False))
