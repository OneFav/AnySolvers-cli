"""Resume/fork decisions on real compact benchmarks and their sealed measurements."""
import shutil
import unittest

import yaml

import test_benchmark_runs as fixture
from anysolvers.core import common


class ScorerRevisionTests(unittest.TestCase):
    cli = fixture.BenchmarkRuns.cli

    def setUp(self):
        fixture.BenchmarkRuns.setUp(self)
        self.run = 'trial/001'
        self.batch = self.project / 'runs' / self.run
        self.scorer = self.package / 'env/evaluate.py'
        self.cli('run', 'init', 'trial', '--benchmark', 'scheduling', '--config', 'settings.yaml')

    def measure(self, run, eid):
        return self.cli('measure', '--run', run, '--candidate', 'baseline', '--dataset', 'dev', '--evaluation', eid)

    def change_score(self, path, offset):
        path.write_text(self.scorer.read_text().replace('"score": weighted_tardiness,',
                                                        f'"score": weighted_tardiness + {offset},'))

    def test_bind_keeps_accepted_configuration_and_old_binds_can_fork(self):
        prior = common.read_yaml(self.batch/'run.yaml')
        self.cli('run', 'bind', self.run, 'datasets', 'feedback-challenges')
        accepted = common.read_yaml(self.batch/'run.yaml')
        state = common.read_json(self.batch/'state.json')
        self.assertEqual(state['accepted_run_document'], accepted)
        self.assertEqual(state['configuration']['document_sha'], common.digest(accepted))
        self.assertEqual(self.cli('status', self.run)['changes']['action'], 'none')
        self.measure(self.run, 'baseline-dev')

        # Simulate a batch whose last bind predates the snapshot fix.
        state = common.read_json(self.batch/'state.json')
        state['accepted_run_document'] = prior
        common.write_json(self.batch/'state.json', state)
        self.assertEqual(self.cli('status', self.run)['changes']['action'], 'none')
        self.change_score(self.scorer, 7)
        fork = self.cli('run', 'resume', self.run)
        self.assertEqual(fork['run_id'], 'trial/002')
        for batch in (self.batch, self.batch.parent / '002'):
            self.assertEqual(common.read_json(batch/'state.json')['accepted_run_document'], accepted)

    def test_minor_comment_then_diagnostic_then_semantic_repair(self):
        initial = self.measure(self.run, 'baseline-dev')
        self.scorer.write_text('# explanation\n' + self.scorer.read_text())
        result = self.cli('run', 'resume', self.run)
        self.assertEqual(result['run_id'], self.run)
        self.assertEqual(result['scorer_change']['classification'], 'minor')
        self.assertEqual(result['stale_evaluations'], [])

        self.scorer.write_text(self.scorer.read_text().replace('order must be a list', 'order must be an array'))
        result = self.cli('run', 'resume', self.run)
        self.assertEqual(result['run_id'], self.run)
        self.assertEqual(result['scorer_change']['reason'], 'only documentation or exception messages changed')
        self.assertEqual(result['stale_evaluations'], ['baseline-dev'])

        replacement = self.project / 'corrected.py'
        self.change_score(replacement, 3)
        result = self.cli('run', 'resume', self.run, '--scorer', str(replacement), '--scorer-change', 'minor')
        self.assertEqual(result['run_id'], self.run)
        self.assertEqual(result['scorer_change']['mode'], 'minor')
        self.assertEqual(result['stale_evaluations'], ['baseline-dev'])
        self.assertNotIn('scorer_change', self.cli('run', 'resume', self.run))
        repaired = self.cli('run', 'retry-evaluation', self.run, '--evaluation', 'baseline-dev')
        self.assertEqual(repaired['score'], initial['score'] + 3)
        state = common.read_json(self.batch/'state.json')
        prior = state['evaluation_history']['baseline-dev'][0]['summary']
        self.assertEqual(common.read_json(self.batch/prior)['score'], initial['score'])

    def test_same_evaluation_id_across_equivalent_scorers_still_checks_limits(self):
        eid = 'baseline-dev'
        initial = self.measure(self.run, eid)
        state = common.read_json(self.batch/'state.json')
        seal = state['evaluation_hashes'][eid]
        summary = self.batch / state['evaluations'][eid]
        evidence = summary.read_bytes()
        for note in ('first clarification', 'second clarification'):
            self.scorer.write_text(self.scorer.read_text() + f'\n# {note}\n')
            resumed = self.cli('run', 'resume', self.run)
            self.assertEqual(resumed['stale_evaluations'], [])
            replay = self.measure(self.run, eid)
            self.assertTrue(replay['cached'])
            self.assertEqual(replay['score'], initial['score'])
            self.assertEqual(summary.read_bytes(), evidence)
            self.assertEqual(common.read_json(self.batch/'state.json')['evaluation_hashes'], {eid: seal})

        document = common.read_yaml(self.batch/'run.yaml')
        document['compute']['limits']['cpu_s'] -= 1
        (self.batch/'run.yaml').write_text(yaml.safe_dump(document))
        self.cli('run', 'resume', self.run)
        error = self.cli('measure', '--run', self.run, '--candidate', 'baseline', '--dataset', 'dev',
                         '--evaluation', eid, fail=True)
        self.assertIn('different request', error)

    def test_major_forks_only_started_batch_and_can_repeat_the_request(self):
        self.change_score(self.scorer, 3)
        empty = self.cli('run', 'resume', self.run)
        self.assertEqual(empty['run_id'], self.run)
        self.assertEqual(empty['scorer_change']['classification'], 'major')
        old = self.measure(self.run, 'baseline-dev')
        self.scorer.write_text(self.scorer.read_text().replace('weighted_tardiness + 3,', 'weighted_tardiness + 7,'))
        document = common.read_yaml(self.batch/'run.yaml')
        document['budgets']['researchers'] = 3
        (self.batch/'run.yaml').write_text(yaml.safe_dump(document))
        fork = self.cli('run', 'resume', self.run)
        self.assertEqual(fork['run_id'], 'trial/002')
        self.assertEqual(fork['forked_from'], self.run)
        self.assertEqual(self.cli('run', 'config', self.run)['budgets']['researchers'], 1)
        self.assertEqual(self.cli('run', 'config', fork['run_id'])['budgets']['researchers'], 3)
        status = self.cli('run', 'status', fork['run_id'])
        self.assertEqual((status['sessions'], status['evaluations']), ([], 0))
        self.assertEqual(self.measure(self.run, 'old-inputs')['score'], old['score'])
        self.assertEqual(self.measure(fork['run_id'], 'new-inputs')['score'], old['score'] + 4)
        replay = self.cli('run', 'resume', self.run)
        self.assertTrue(replay['reused_batch'])
        self.assertEqual(replay['run_id'], fork['run_id'])
        self.assertFalse((self.batch.parent/'003').exists())

    def test_old_pre_snapshot_batch_requires_original_bytes_once(self):
        self.measure(self.run, 'baseline-dev')
        state = common.read_json(self.batch / 'state.json')
        snapshot = self.project / state.pop('benchmark_snapshot')
        shutil.rmtree(snapshot)
        state.pop('accepted_run_document')
        state.pop('source_scorer_sha')
        common.write_json(self.batch / 'state.json', state)
        original = self.scorer.read_bytes()
        self.scorer.write_bytes(original + b'\n# edited\n')
        self.assertIn('Restore the original benchmark', self.cli('run', 'resume', self.run, fail=True))
        self.scorer.write_bytes(original)
        self.assertTrue(self.cli('run', 'resume', self.run)['resumed'])
        self.assertTrue(snapshot.is_dir())

    def test_rescoring_reopens_selection_and_forks_after_report(self):
        ideas = 'research/ideas/starts.json'
        common.write_json(self.batch/ideas, dict(schema_version=1, ideas=[dict(
            idea_id='ordering', hypothesis='Compare two job orders', mechanism='Compare sequence',
            first_change='Reverse the order', risks='Cost may increase', source_refs=[])]))
        self.cli('run', 'deliver', self.run, 'ideas', ideas, '--module', 'ideas')
        session = self.cli('research', self.run, '--actor', 'fixture', '--idea', 'ordering')
        self.cli('run', 'activate-session', self.run, '--actor', 'fixture', '--native-id', 'test-worker')
        sid = session['session_id']
        env = dict(ANYSOLVERS_RUN=self.run, ANYSOLVERS_SESSION=sid)
        evaluations = []
        for name, op in (('forward', ''), ('backward', '[::-1]')):
            source = f'research/drafts/{sid}/{name}.py'
            (self.batch/source).write_text('def solve(case):\n    return {"order": '
                                          + '[job["id"] for job in case["jobs"]]' + op + '}\n')
            measured = self.cli('session', 'evaluate', '--source', source, '--id', name, '--dataset', 'dev', env=env)
            evaluations.append(measured['evaluation_id'])
        common.write_json(self.batch/'research/inbox/end.json', dict(
            id='end', session_id=sid, candidate_id='forward', evidence_ids=evaluations,
            learned='Two orders scored', failed_or_uncertain='No additional evidence', next_iteration_id=None))
        self.cli('session', 'record', 'checkpoint', 'research/inbox/end.json', env=env)
        self.cli('run', 'end-session', self.run, '--actor', 'fixture', '--status', 'completed')
        first = self.cli('run', 'select', self.run)

        self.scorer.write_text(self.scorer.read_text().replace('"score": weighted_tardiness,',
                                                               '"score": -weighted_tardiness,'))
        repaired = self.cli('run', 'resume', self.run, '--scorer-change', 'minor')
        self.assertEqual(set(repaired['stale_evaluations']), set(evaluations))
        state = common.read_json(self.batch/'state.json')
        self.assertEqual(state['selection_history'], [first])
        self.assertIsNone(state['selection'])
        for eid in evaluations:
            self.cli('run', 'retry-evaluation', self.run, '--evaluation', eid)
        second = self.cli('run', 'select', self.run)
        self.assertNotEqual(first['candidate_id'], second['candidate_id'])

        (self.batch/'final/report.md').write_text('Evidence for the revised scoring rule.\n')
        common.write_json(self.batch/'final/report.json', dict(schema_version=1, report_id='report',
                          report_file='final/report.md', evaluation_ids=evaluations))
        self.cli('run', 'deliver', self.run, 'report', 'final/report.json', '--module', 'final')
        self.scorer.write_text(self.scorer.read_text().replace('order must be a list', 'order must be an array'))
        fork = self.cli('run', 'resume', self.run)
        self.assertEqual(fork['run_id'], 'trial/002')
        self.assertIn('sealed final', fork['scorer_change']['decision_reason'])
        self.assertEqual(self.cli('run', 'status', self.run)['artifacts']['report'], ['report'])
        self.assertEqual(self.cli('run', 'status', fork['run_id'])['artifacts']['report'], [])
