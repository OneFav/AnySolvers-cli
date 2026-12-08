"""Batch and per-researcher evaluation usage, including pending reservations."""


def actor_evaluation_counts(state, records, actor):
    """Count actual measurements and outstanding reservations across this actor's rounds."""
    owned = {s['session_id'] for s in state['sessions'] if s['actor'] == actor}
    used = reserved = 0
    for rid, request in records.items():
        if request['kind'] != 'request' or request['session_id'] not in owned:
            continue
        eid = request['payload']['evaluation_id']
        response = records.get(rid + '-response')
        if response:
            # A denied request and a cache hit on another ID do not create a measurement.
            measured = response['payload']['evaluation']
            if measured and measured['evaluation_id'] == eid and eid in state['evaluations']:
                used += 1
        elif eid in state['evaluations']:
            used += 1
        else:
            reserved += 1
    return used, reserved


def remaining(cfg, state, records, actor=None):
    limits = []
    batch_limit = cfg['budgets']['evaluation_calls']
    if batch_limit is not None:
        reserved = sum(r['kind'] == 'request' and k + '-response' not in records
                       and r['payload']['evaluation_id'] not in state['evaluations']
                       for k, r in records.items())
        limits.append(batch_limit - len(state['evaluations']) - reserved)
    personal_limit = cfg.get('researchers', {}).get(actor, {}).get('evaluation_calls')
    if personal_limit is not None:
        used, reserved = actor_evaluation_counts(state, records, actor)
        limits.append(personal_limit - used - reserved)
    return max(0, min(limits)) if limits else None


def check_evaluation_budget(cfg, state, records, actor):
    if remaining(cfg, state, records, actor) == 0:
        raise ValueError('evaluation_calls budget exhausted or reserved for this researcher or batch')
