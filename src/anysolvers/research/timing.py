"""Trusted research clocks and the leases that can hold a preflight open."""
import datetime as dt
import fcntl
import uuid

from anysolvers.core import common as c
from anysolvers.run.state import SessionState


def time_limit(cfg, session: SessionState):
    assignment = session.get('researcher') or cfg.get('researchers', {}).get(session.get('actor'))
    return (assignment or cfg['budgets'])['session_wall_s']


def research_time(cfg, session: SessionState, now=None):
    """Derive elapsed time from tool-owned intervals, never caller-reported durations."""
    until = dt.datetime.fromisoformat(now or session.get('finished_at') or c.utc())
    registered = dt.datetime.fromisoformat(session['started_at'])
    activated = session.get('activated_at')
    limit = time_limit(cfg, session)
    if until < registered:
        raise ValueError('session clock precedes registration')
    if not activated:
        return dict(activated=False, active_research_s=0.0, evaluation_wait_s=0.0,
                    wall_elapsed_s=0.0, launch_wait_s=(until-registered).total_seconds(),
                    remaining_s=limit, exhausted=False,
                    pending_request_ids=[], pending_preflight_ids=[])
    start = dt.datetime.fromisoformat(activated)
    if start < registered or until < start:
        raise ValueError('invalid research activation clock')
    intervals = []
    pending_requests, pending_preflights = [], []
    for kind, waits in (('request', session.get('evaluation_waits', {})),
                        ('preflight', session.get('preflight_waits', {})),
                        ('downtime', session.get('downtime', {}))):
        for key, wait in waits.items():
            began = dt.datetime.fromisoformat(wait['started_at'])
            ended = dt.datetime.fromisoformat(wait['finished_at']) if wait['finished_at'] else until
            if began < start or ended < began or ended > until:
                raise ValueError('invalid trusted evaluation clock interval')
            intervals.append((began, ended))
            if wait['finished_at'] is None:
                (pending_requests if kind == 'request' else pending_preflights).append(key)
    # The union also makes overlapping trusted intervals safe against double credit.
    merged = []
    for began, ended in sorted(intervals):
        if merged and began <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], ended))
        else:
            merged.append((began, ended))
    excluded = sum((end-begin).total_seconds() for begin, end in merged)
    wall = (until-start).total_seconds()
    elapsed = max(0.0, wall-excluded)
    return dict(activated=True, active_research_s=elapsed, evaluation_wait_s=excluded,
                wall_elapsed_s=wall, launch_wait_s=(start-registered).total_seconds(),
                remaining_s=max(0.0, limit-elapsed),
                exhausted=elapsed >= limit,
                pending_request_ids=pending_requests, pending_preflight_ids=pending_preflights)


def request_busy(run, request_id, *, preflight=False):
    """Check live leases under the mutation lock. New callers must reload state under that lock."""
    locks = c.contained(run, 'research/.requests')
    if request_id is None:
        # Older preflight records omitted the request ID. Any live client could own this wait.
        paths = locks.glob('*.client.lock')
    else:
        rid = c.identifier(request_id)
        paths = [locks / (rid + '.client.lock')]
        if not preflight:
            paths.append(locks / (rid + '.lock'))
    for path in paths:
        if path.exists():
            with c.contained(locks, path.name).open('rb') as lease:
                try:
                    fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True
    return False


def open_preflight(session: SessionState, request_id: str, now: str) -> str:
    if any(wait['finished_at'] is None for wait in session['evaluation_waits'].values()):
        raise ValueError('resolve the existing request before admitting another')
    token = uuid.uuid4().hex
    session.setdefault('preflight_waits', {})[token] = dict(request_id=request_id, started_at=now, finished_at=None)
    return token


def close_preflight(cfg, session: SessionState, token: str, now: str) -> bool:
    wait = session['preflight_waits'][token]
    if wait['finished_at'] is not None:
        return False
    wait['finished_at'] = now
    research_time(cfg, session, now)
    return True


def close_orphan_preflights(run, cfg, session: SessionState, now: str) -> list[str]:
    closed = []
    for token, wait in session.get('preflight_waits', {}).items():
        if wait['finished_at'] is None and not request_busy(run, wait.get('request_id'), preflight=True):
            close_preflight(cfg, session, token, now)
            closed.append(token)
    return closed
