"""Durable exchange intents; recovery only publishes already validated metadata.

All calls hold the run mutation lock. Evaluation side effects have a separate
completion receipt and are never replayed by this journal.
"""
from anysolvers.core import common as c
from anysolvers.research.timing import research_time, time_limit
from anysolvers.run.state import exchange_records


def prepare(run, cfg, record):
    path = c.contained(run, 'research/journal/' + c.identifier(record['record_id']) + '.json')
    if path.exists():
        raise ValueError('existing tool intent requires reconciliation')
    intent = dict(config_sha=c.digest(cfg), record=record, record_sha=c.digest(record))
    c.write_json(path, intent)
    # Persist the newly created journal directory entry as well.
    c.sync_directory(path.parent.parent)


def intents(run, cfg, state):
    directory = c.contained(run, 'research/journal')
    for path in sorted(directory.glob('*.json')):
        path = c.contained(directory, path.name)
        value = c.read_json(path)
        record = value['record']
        rid = c.identifier(record['record_id'])
        owners = [s for s in state['sessions'] if s['session_id'] == record['session_id']]
        if (path.name != rid + '.json' or len(owners) != 1
                or value['config_sha'] not in [owners[0]['config_sha'], *owners[0].get('config_history', [])]
                or value['record_sha'] != c.digest(record) or record['run_id'] != cfg['run_id']
                or record['kind'] not in ('request', 'response', 'notebook', 'finding', 'reuse')):
            raise ValueError('tool intent identity or content changed')
        yield record


def audit(run, cfg, state):
    refs = exchange_records(state)
    found = set()
    for record in intents(run, cfg, state):
        rid = record['record_id']
        ref = refs.get(rid)
        if not ref:
            raise ValueError('pending tool intent requires reconciliation: ' + rid)
        relative = 'research/exchange/' + record['kind'] + '/' + rid + '.json'
        if (ref['path'] != relative or ref['kind'] != record['kind']
                or c.read_json(c.contained(run, relative)) != record):
            raise ValueError('tool intent differs from committed record')
        found.add(rid)
    if found != set(refs):
        raise ValueError('committed exchange record is missing its durable intent')


def publish(run, cfg, state, session, record, *, recovering=False):
    """Publish one exchange file, its wait interval and its state reference under the run lock."""
    rid = c.identifier(record['record_id'])
    kind, at = record['kind'], record['at']
    refs = state.setdefault('extensions', {}).setdefault('research_exchange', {})
    if rid in refs:
        raise ValueError('collaborative research record ID exists; never overwrite it')
    if kind != 'response' and rid.endswith('-response'):
        raise ValueError('response suffix is reserved for trusted responses')
    relative = 'research/exchange/' + kind + '/' + rid + '.json'
    path = c.contained(run, relative)
    if path.exists():
        if not recovering:
            raise ValueError('unregistered collaborative research file requires reconciliation')
        if c.read_json(path) != record:
            raise ValueError('tool result differs from durable intent')
    if kind == 'request':
        session['evaluation_waits'][rid] = dict(started_at=at, finished_at=None)
    elif kind == 'response':
        payload = record['payload']
        request_id = payload['request_id']
        request = refs.get(request_id)
        wait = session['evaluation_waits'].get(request_id)
        if not request or request['kind'] != 'request' or rid != request_id + '-response' or wait is None:
            raise ValueError('response intent lacks its original request')
        if wait['finished_at'] is not None:
            raise ValueError('evaluation wait already closed')
        wait['finished_at'] = at
        if not recovering:
            remaining = research_time(cfg, session, at)['remaining_s']
            if remaining <= time_limit(cfg, session) * 0.1 and not session.get('budget_notice'):
                record['payload'] = dict(payload, budget_notice={'remaining_s': int(remaining)})
        if 'budget_notice' in record['payload']:
            session['budget_notice'] = rid

    if not recovering:
        prepare(run, cfg, record)
    c.write_json(path, record)
    refs[rid] = dict(path=relative, sha=c.sha(path), kind=kind)
    c.save_state(run, state)
    if not recovering:
        c.event(run, 'exchange-' + kind, record_id=rid, session_id=session['session_id'], sha=refs[rid]['sha'])


def reconcile(run, cfg, state):
    recovered = []
    # Preserve submission order so a response always follows its pending request.
    for record in sorted(intents(run, cfg, state), key=lambda row: (row['at'], row['record_id'])):
        rid = record['record_id']
        if rid in exchange_records(state):
            continue
        sessions = [s for s in state['sessions'] if s['session_id'] == record['session_id']]
        if len(sessions) != 1 or sessions[0]['status'] != 'active' or state.get('selection'):
            raise ValueError('tool intent no longer belongs to an active session')
        publish(run, cfg, state, sessions[0], record, recovering=True)
        recovered.append(rid)
    audit(run, cfg, state)
    return recovered
