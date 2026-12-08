"""Per-researcher admission and provenance; the main session follows the bound research workflow.

No model is called here. Separate researchers can be active together, while the
short state mutation lock protects bookkeeping and each actor advances in order.
"""
import copy
import datetime as dt

from anysolvers.core import common as c
from anysolvers.core.execution import resolve
from anysolvers.core.module_runtime import invoke
from anysolvers.evaluation import measurements as evaluation
from anysolvers.research.timing import close_orphan_preflights, request_busy, research_time, time_limit
from anysolvers.results import iterations, reports
from anysolvers.run import method_pin


def _open(run, cfg, state, now):
    if state.get('selection'):
        raise ValueError('selection already frozen')
    elapsed = (dt.datetime.fromisoformat(now)
               - dt.datetime.fromisoformat(cfg['created_at'])).total_seconds()
    if elapsed >= cfg['budgets']['run_wall_s']:
        raise ValueError('run admission deadline reached')
    for eid, path in state['evaluations'].items():
        summary = c.read_json(c.contained(run, path))
        if summary['status'] == 'running' and summary.get('cleanup_confirmed') and not summary.get('infrastructure_error'):
            # Each evaluation owns a lease while its cases may share executor slots.
            if invoke(cfg, 'evaluation', evaluation.evaluation_active, run, eid):
                continue
        if (summary['status'] not in ('completed', 'failed')
                or not summary.get('cleanup_confirmed')
                or summary.get('infrastructure_error')):
            raise ValueError('evaluation requires reconciliation before new research')


def prepare_session(run, cfg, state, actor, role, idea_id=None, iteration_id=None, now=None):
    now = now or c.utc()
    c.identifier(actor)
    _open(run, cfg, state, now)
    launch = resolve(cfg, 'research', role, actor=actor)
    if role == 'self' or launch['mode'] != 'subagent':
        raise ValueError('anysolv research start requires a declared research delegate role')
    previous = [s for s in state['sessions'] if s['actor'] == actor]
    if any(s['status'] == 'active' for s in previous):
        raise ValueError('this actor already has an active research session')
    assignment = launch.get('researcher')
    if assignment is None:
        actors = {s['actor'] for s in state['sessions']}
        if actor not in actors and len(actors) >= cfg['budgets']['researchers']:
            raise ValueError('researcher budget exhausted')
    rounds = assignment['rounds'] if assignment else cfg['budgets']['rounds_per_researcher']
    if len(previous) >= rounds:
        raise ValueError('round budget exhausted')
    if (cfg['budgets']['evaluation_calls'] is not None
            and len(state['evaluations']) >= cfg['budgets']['evaluation_calls']):
        raise ValueError('evaluation budget exhausted')
    if bool(idea_id) == bool(iteration_id):
        raise ValueError('provide exactly one --idea or --iteration')
    if previous and not iteration_id:
        raise ValueError('later generations require an algorithm iteration')
    parent = None
    if idea_id:
        c.identifier(idea_id)
        ideas = [idea for record in state['deliveries']['ideas'].values()
                 for idea in record['manifest']['ideas'] if idea['idea_id'] == idea_id]
        if len(ideas) != 1:
            raise ValueError('unknown or ambiguous idea reference')
    else:
        c.identifier(iteration_id)
        record = state['deliveries'].get('iteration', {}).get(iteration_id)
        if record is None:
            raise ValueError('unknown iteration reference')
        if any(s.get('iteration_id') == iteration_id for s in previous):
            raise ValueError('iteration was already consumed by this actor')
        invoke(cfg, 'selections', iterations.validate_delivery, run, cfg, state,
               record['manifest'], None, cfg['modules']['selections'])
        parent = record['manifest']['parent_candidate']
    generation = len(previous) + 1
    session = {
        'session_id': c.identifier(actor + '-r' + format(generation, '03d')),
        'actor': actor, 'generation': generation, 'status': 'active',
        'started_at': now, 'activated_at': None, 'native_id': None, 'module': 'research',
        'evaluation_waits': {}, 'preflight_waits': {},
        'role': role, 'profile': launch['profile'],
        'spawn_options': copy.deepcopy(launch['spawn_options']),
        'config_sha': state['config_sha'], 'idea_id': idea_id,
        'iteration_id': iteration_id, 'parent_candidate': parent,
    }
    if assignment is not None:
        session['researcher'] = copy.deepcopy(assignment)
    return session


def commit_session(run, state, session):
    state['sessions'].append(session)
    c.save_state(run, state)
    c.event(run, 'begin-session', **session)
    return session


def begin_session(run, cfg, state, actor, role, idea_id=None, iteration_id=None, now=None):
    return commit_session(run, state, prepare_session(run, cfg, state, actor, role, idea_id, iteration_id, now))


def activate_session(run, cfg, state, actor, native_id, now=None):
    """Coordinator records a successful native spawn before research is admitted."""
    c.identifier(actor)
    if not isinstance(native_id, str) or not native_id.strip():
        raise ValueError('activation requires the actual native session ID')
    found = [s for s in state['sessions'] if s['actor'] == actor and s['status'] == 'active']
    if len(found) != 1:
        raise ValueError('no unique active session for actor')
    session = found[0]
    if any(native_id in s.get('previous_native_ids', []) or
           (s is not session and s.get('native_id') == native_id) for s in state['sessions']):
        raise ValueError('collaborative research continuation must use a fresh native session')
    if session.get('activated_at'):
        if session['native_id'] != native_id:
            raise ValueError('active session is already bound to a different native session')
        return session
    activated = now or c.utc()
    _open(run, cfg, state, activated)
    if dt.datetime.fromisoformat(activated) < dt.datetime.fromisoformat(session['started_at']):
        raise ValueError('session activation precedes registration')
    session.update(activated_at=activated, native_id=native_id)
    c.save_state(run, state)
    c.event(run, 'activate-session', session_id=session['session_id'], native_id=native_id,
            activated_at=activated)
    return session


def resume_session(run, cfg, state, actor, native_id, stopped_at=None):
    now = c.utc()
    found = [s for s in state['sessions'] if s['actor'] == actor and s['status'] == 'active']
    if len(found) != 1:
        raise ValueError('no unique active session for actor')
    session = found[0]
    if not session.get('activated_at') or session['native_id'] == native_id:
        return activate_session(run, cfg, state, actor, native_id, now)
    if not native_id.strip() or any(native_id in [s.get('native_id'), *s.get('previous_native_ids', [])]
                                   for s in state['sessions']):
        raise ValueError('replacement requires a fresh native session ID')
    previous = session['native_id']
    if stopped_at:
        stopped = dt.datetime.fromisoformat(stopped_at)
        start = dt.datetime.fromisoformat(session.get('replaced_at', session['activated_at']))
        if stopped.tzinfo is None or not start <= stopped <= dt.datetime.fromisoformat(now):
            raise ValueError('stopped-at must fall within this native session')
        session.setdefault('downtime', {})[previous] = dict(started_at=stopped_at, finished_at=now)
    close_orphan_preflights(run, cfg, session, now)
    session.setdefault('previous_native_ids', []).append(previous)
    session.update(native_id=native_id, replaced_at=now)
    c.save_state(run, state)
    c.event(run, 'resume-session', session_id=session['session_id'], previous=previous, native_id=native_id)
    return session


def end_session(run, cfg, state, actor, status, native_id=None, now=None):
    c.identifier(actor)
    if status not in ('completed', 'failed'):
        raise ValueError('session must end completed or failed')
    active = [s for s in state['sessions'] if s['actor'] == actor and s['status'] == 'active']
    if len(active) != 1:
        raise ValueError('no unique active session for actor')
    session = active[0]
    if native_id is not None and native_id != session.get('native_id'):
        raise ValueError('anysolv research end requires the native ID of the activated session')
    if status == 'completed' and not session.get('activated_at'):
        raise ValueError('completed session must have an activated native session')
    finished = now or c.utc()
    timing = research_time(cfg, session, finished)
    if timing['pending_request_ids'] or timing['pending_preflight_ids']:
        raise ValueError('pending evaluation waits require reconciliation before ending session')
    session.update(status=status, finished_at=finished, elapsed_s=timing['active_research_s'],
                   research_time=timing, over_budget=timing['exhausted'])
    if 'record_round' in cfg['modules']['selections']['handlers']:
        invoke(cfg, 'selections', reports.record_round, run, cfg, state, session['session_id'])
    c.save_state(run, state)
    c.event(run, 'end-session', **session)
    return session


def starting_content(state, session):
    if session.get('idea_id'):
        found = [idea for ref in state['deliveries']['ideas'].values()
                 for idea in ref['manifest']['ideas'] if idea['idea_id'] == session['idea_id']]
        if len(found) != 1:
            raise ValueError('round starting idea source is missing or ambiguous')
        return 'initial', session['idea_id'], found[0]
    return 'iteration', session['iteration_id'], state['deliveries']['iteration'][session['iteration_id']]['manifest']


def seal_start(run, state, session):
    kind, source_id, content = starting_content(state, session)
    snapshot = dict(schema_version=1, session_id=session['session_id'], actor=session['actor'],
                    generation=session['generation'], kind=kind, idea_id=source_id,
                    content=content, content_sha=c.digest(content))
    relative = 'research/ideas/' + session['session_id'] + '.json'
    path = c.contained(run, relative)
    if path.exists() and c.read_json(path) != snapshot:
        raise ValueError('unregistered round starting idea differs; reconciliation required')
    c.write_json(path, snapshot)
    session['starting_idea'] = dict(path=relative, sha=c.sha(path), **snapshot)


def verify_start(run, state, session):
    start = session.get('starting_idea')
    if not start:
        raise ValueError('round starting idea is missing')
    kind, source_id, content = starting_content(state, session)
    expected = dict(schema_version=1, session_id=session['session_id'], actor=session['actor'],
                    generation=session['generation'], kind=kind, idea_id=source_id,
                    content=content, content_sha=c.digest(content))
    path = c.contained(run, start['path'])
    if (start['path'] != 'research/ideas/' + session['session_id'] + '.json'
            or c.sha(path) != start['sha'] or c.read_json(path) != expected
            or {k: v for k, v in start.items() if k not in ('path', 'sha')} != expected):
        raise ValueError('round starting idea binding changed')


def with_workspace(run, cfg, state, session):
    sid = session['session_id']
    method = method_pin.selected(run, state.get('method'))
    return dict(session, working_directory=str(c.contained(run, 'research/drafts/' + sid)),
                researcher_guide=str(c.ENGINE_ROOT / '.agents/skills/anysolvers-run/references/researcher.md'),
                environment={'ANYSOLVERS_RUN': cfg['run_id'], 'ANYSOLVERS_SESSION': sid,
                             'ANYSOLVERS_PROJECT_ROOT': str(c.ROOT),
                             'ANYSOLVERS_ENGINE_ROOT': str(c.ENGINE_ROOT), **method_pin.worker_environment(method)})
