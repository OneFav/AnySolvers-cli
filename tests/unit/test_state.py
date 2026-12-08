"""Small invariants shared by batch creation, resume, binding and recovery."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from anysolvers.core import io
from anysolvers.research import timing
from anysolvers.run import state


class ConfigurationTests(unittest.TestCase):
    def test_compact_snapshot_tracks_the_accepted_digest(self):
        batch = {'benchmark_snapshot': 'runs/task/revision'}
        document = {'researchers': {'alice': {'rounds': 2}}}
        cfg = {'run_id': 'task/001'}
        lock = {'document_sha': io.digest(document)}
        self.assertTrue(state.accept_configuration(batch, document, cfg, lock))
        self.assertFalse(state.accept_configuration(batch, document, cfg, lock))
        self.assertEqual(batch['config_sha'], io.digest(cfg))
        accepted = deepcopy(batch)
        document['researchers']['alice']['rounds'] = 5
        with self.assertRaisesRegex(ValueError, 'configuration lock'):
            state.accept_configuration(batch, document, cfg, lock)
        self.assertEqual(batch, accepted)

    def test_shared_deliveries_stay_in_the_view_only(self):
        batch = {'deliveries': {'dataset': {'dev': {'scope': 'initialization'}, 'challenge': {}}}}
        with tempfile.TemporaryDirectory() as root:
            state.save_state(Path(root), batch)
            self.assertEqual(io.read_json(Path(root) / 'state.json')['deliveries'], {'dataset': {'challenge': {}}})
        self.assertIn('dev', batch['deliveries']['dataset'])


class PreflightTests(unittest.TestCase):
    def test_close_once_even_when_a_recovered_session_predates_preflight_waits(self):
        start, end = '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:05+00:00'
        session = {'started_at': start, 'activated_at': start, 'evaluation_waits': {}}
        cfg = {'budgets': {'session_wall_s': 30}}
        token = timing.open_preflight(session, 'req', start)
        self.assertTrue(timing.close_preflight(cfg, session, token, end))
        self.assertFalse(timing.close_preflight(cfg, session, token, end))
        elapsed = timing.research_time(cfg, session, end)
        self.assertEqual(elapsed['evaluation_wait_s'], 5)
        self.assertEqual(elapsed['remaining_s'], 30)
        self.assertEqual(elapsed['pending_preflight_ids'], [])
