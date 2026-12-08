"""Pure accounting across sessions and queued measurements."""
import unittest

from anysolvers.research import budgets


class PersonalUsageTests(unittest.TestCase):
    def test_charge_actual_measurements_once_across_rounds_and_pending_reservations(self):
        state = {'sessions': [dict(actor='r1', session_id='s1'), dict(actor='r1', session_id='s2'),
                              dict(actor='r2', session_id='s3')],
                 'evaluations': {'done': 'a', 'running': 'b', 'other': 'c', 'baseline': 'd'}}
        records = {}
        def request(eid, session, result=None):
            records[eid] = dict(kind='request', session_id=session, payload=dict(evaluation_id=eid))
            if result is not None:
                records[eid + '-response'] = dict(kind='response', session_id=session, payload=dict(evaluation=result))

        request('done', 's1', {'evaluation_id': 'done'})
        request('cache', 's1', {'evaluation_id': 'done'})
        request('running', 's2')
        request('queued', 's2')
        request('other', 's3', {'evaluation_id': 'other'})
        request('denied', 's2')
        records['denied-response'] = dict(kind='response', session_id='s2', payload=dict(evaluation=None))
        self.assertEqual(budgets.actor_evaluation_counts(state, records, 'r1'), (2, 1))
        cfg = {'budgets': {'evaluation_calls': 6}, 'researchers': {'r1': {'evaluation_calls': 3}}}
        self.assertEqual(budgets.remaining(cfg, state, records), 1)
        self.assertEqual(budgets.remaining(cfg, state, records, 'r1'), 0)
        self.assertEqual(budgets.actor_evaluation_counts(state, records, 'r2'), (1, 0))
