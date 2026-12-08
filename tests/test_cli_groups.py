"""Exercise the public research and result groups against the same batch as legacy commands."""
import json
from pathlib import Path
import unittest

import test_benchmark_runs as fixtures


class CommandGroupsTests(unittest.TestCase):
    setUp = fixtures.BenchmarkRuns.setUp
    cli = fixtures.BenchmarkRuns.cli

    def test_researcher_and_coordinator_commands_share_receipts(self):
        run = self.cli('run', 'init', 'trial', '--benchmark', 'scheduling', '--config', 'settings.yaml')['run_id']
        directory = self.project / 'runs' / run
        ideas = 'research/ideas/seed.json'
        (directory / ideas).write_text(json.dumps({'schema_version': 1, 'ideas': [{
            'idea_id': 'fifo', 'hypothesis': 'Input order gives a feasible schedule', 'mechanism': 'FIFO',
            'first_change': 'Keep input order', 'risks': 'Late jobs', 'source_refs': []}]}))
        self.cli('result', 'deliver', run, 'ideas', ideas)
        preview = self.cli('run', 'launch-spec', '--run', run, '--actor', 'r1')
        worker = self.cli('research', 'start', run, '--actor', 'r1', '--idea', 'fifo')
        self.assertEqual(preview['spawn_options'], worker['spawn_options'])
        engine = Path(worker['environment']['ANYSOLVERS_ENGINE_ROOT'])
        self.assertFalse((engine / 'modules').exists())
        guide = Path(worker['researcher_guide'])
        self.assertTrue(guide.is_relative_to(engine / '.agents/skills'))
        self.assertTrue(guide.is_file())
        self.cli('research', 'activate', run, '--actor', 'r1', '--native-id', 'fixture-worker')
        sid = worker['session_id']
        env = worker['environment']
        self.assertEqual(self.cli('research', 'context', env=env)['session_id'], sid)
        self.assertEqual(self.cli('session', 'context', run, '--session', sid)['session_id'], sid)
        draft = 'research/inbox/checkpoint.json'
        (directory / draft).write_text(json.dumps({
            'id': 'checkpoint', 'candidate_id': None, 'evidence_ids': [],
            'learned': 'Prepared a FIFO candidate.', 'failed_or_uncertain': 'Quality unknown.',
            'next_iteration_id': None}))
        registered = self.cli('research', 'checkpoint', draft, '--run', run, '--session', sid)
        self.assertEqual(registered['kind'], 'notebook')
        self.assertTrue((directory / registered['path']).is_file())
        ended = self.cli('research', 'end', run, '--actor', 'r1', '--native-id', 'fixture-worker',
                         '--status', 'completed')
        self.assertEqual(ended['status'], 'completed')

        score = self.cli('result', 'measure', '--run', run, '--candidate', 'baseline',
                         '--dataset', 'dev', '--evaluation', 'baseline-dev')
        details = self.cli('measure', '--run', run, '--details', 'baseline-dev')
        self.assertTrue(score['all_valid'])
        self.assertEqual(score['score'], details['summary']['score'])
        self.assertEqual(self.cli('result', 'measure', run, '--details', 'baseline-dev'), details)
        self.assertEqual(self.cli('result', 'measure', '--details', 'baseline-dev',
                                  env={'ANYSOLVERS_RUN': run}), details)
        self.assertIn('not allowed', self.cli('result', 'measure', run, '--run', run,
                                              '--details', 'baseline-dev', fail=True))


if __name__ == '__main__':
    unittest.main()
