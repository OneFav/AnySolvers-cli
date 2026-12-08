"""Check the coordinator's read-only view across real exchange and measurement transitions."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import yaml

import test_collaboration as fixture
import test_benchmark_runs as portable
import test_contracts as helpers
from anysolvers.run.status import status
from anysolvers.evaluation import executor
from anysolvers.evaluation import measure
from anysolvers.run import run
from anysolvers.research import session as research
from anysolvers.core import common as c


class StatusTests(unittest.TestCase):
    command = helpers.ContractTests.command
    snapshot = helpers.ContractTests.snapshot
    write_candidate = helpers.ContractTests.write_candidate
    request = fixture.CollaborationTests.request
    candidate = fixture.CollaborationTests.candidate
    draft = fixture.CollaborationTests.draft

    def setUp(self):
        helpers.ContractTests.setUp(self)
        cfg = c.read_yaml(self.root / 'configs/smoke.yaml')
        cfg['budgets'].update(session_wall_s=600, evaluation_calls=3, probe_calls=1)
        (self.root / 'configs/status.yaml').write_text(yaml.safe_dump(cfg))
        self.run_id = 'contract-study/002'
        run.init(self.run_id, 'configs/status.yaml')

    def test_pending_running_and_settled_receipt_charge_one_call(self):
        self.session = self.command('begin-session', actor='r1', idea='idea-a')
        self.candidate()
        self.draft('request', dict(id='pending', candidate_id='c1', dataset_id='anchor-a',
                                   evaluation_id='eval1', probe=True))
        queued = status(self.run_id)
        self.assertEqual(queued['researchers'][0]['round'], 1)
        self.assertGreater(queued['researchers'][0]['remaining_research_s'], 0)
        self.assertEqual(queued['researchers'][0]['remaining_rounds'], 1)
        self.assertEqual(queued['budgets']['evaluation_calls'], dict(limit=3, used=0, reserved=1, remaining=2))
        self.assertEqual(queued['budgets']['probe_calls']['remaining'], 0)
        self.assertEqual(queued['pending_requests'][0]['evaluation_status'], 'reserved')

        def during(*args, **kwargs):
            live = status(self.run_id)
            self.assertEqual(live['pending_requests'][0]['evaluation_status'], 'running')
            self.assertEqual(live['evaluations']['outstanding'][0]['evaluation_id'], 'eval1')
            self.assertEqual(live['budgets']['evaluation_calls'], dict(limit=3, used=1, reserved=0, remaining=2))
            return fixture.CollaborationTests.fake(self)

        with patch.object(executor, 'execute', side_effect=during):
            research.command(self.run_id, 'process', request_id='pending')
        finished = status(self.run_id)
        self.assertEqual(finished['pending_requests'], [])
        self.assertEqual(finished['evaluations'], dict(total=1, counts={'completed': 1}, outstanding=[]))
        self.assertEqual(finished['budgets']['probe_calls'], dict(limit=1, used=1, reserved=0, remaining=0))

    def test_selection_and_report_progress(self):
        self.session = self.command('begin-session', actor='r1', idea='idea-a')
        self.candidate()
        self.request()
        with patch.object(executor, 'execute', side_effect=lambda *a, **kw: fixture.CollaborationTests.fake(self)):
            research.command(self.run_id, 'process', request_id='req1')
        helpers.checkpoint_session(self, 'r1')
        self.command('end-session', actor='r1', status='completed')
        self.command('select', candidate='c1')
        result = status(self.run_id)
        self.assertEqual(result['selection']['candidate_id'], 'c1')
        self.assertEqual(result['researchers'][0]['status'], 'completed')
        self.assertEqual(result['final']['phase'], 'awaiting_final_measurements')
        self.assertEqual(result['final']['missing_valid_measurements'],
                         [dict(dataset_id='final-a', candidate_id=c) for c in ('baseline', 'c1')])

    def test_development_shows_registered_ideas_and_current_anchor_baseline(self):
        first = status(self.run_id)['development']
        self.assertIn('idea-a', first['idea_ids'])
        self.assertEqual(first['anchor_datasets'], ['anchor-a'])
        self.assertIsNone(first['baseline'])
        with patch.object(executor, 'execute', side_effect=lambda *a, **kw: fixture.CollaborationTests.fake(self)):
            measure.evaluate(self.run_id, 'baseline', 'anchor-a', 'base1')
        baseline = status(self.run_id)['development']['baseline']
        self.assertEqual((baseline['evaluation_id'], baseline['score'], baseline['all_valid']), ('base1', 1.0, True))
        self.assertTrue((self.snapshot()[0] / baseline['summary_file']).is_file())

    def test_cli_reads_bound_batch_without_creating_state_or_locks(self):
        directory, _, _ = self.snapshot()
        def files():
            return {str(p.relative_to(directory)): c.sha(p) for p in directory.rglob('*') if p.is_file()}

        before = files()
        script = Path(sys.executable).parent / 'anysolv'
        launcher = ([str(script), 'status'] if script.is_file() else
                    [sys.executable, '-B', str(self.root / 'src/anysolvers/cli.py'), 'status'])
        env = dict(os.environ, ANYSOLVERS_ENGINE_ROOT=str(self.root), ANYSOLVERS_PROJECT_ROOT=str(self.root),
                   ANYSOLVERS_RUN=self.run_id, PYTHONPATH=str(helpers.PACKAGE_ROOT))
        result = subprocess.run(launcher, env=env, cwd=self.root, text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data['run_id'], self.run_id)
        self.assertEqual(data['researchers'], [])
        self.assertIsNone(data['selection'])
        self.assertEqual(data['final']['phase'], 'research')
        self.assertEqual(data['budgets']['researchers']['remaining'], 2)
        self.assertEqual(before, files())


class StatusRevisionTests(unittest.TestCase):
    cli = portable.BenchmarkRuns.cli

    def setUp(self):
        portable.BenchmarkRuns.setUp(self)
        self.run_id = 'trial/001'
        self.batch = self.project / 'runs' / self.run_id
        self.scorer = self.package / 'env/evaluate.py'
        self.cli('run', 'init', 'trial', '--benchmark', 'scheduling', '--config', 'settings.yaml')

    def test_staged_yaml_and_scorer_show_effective_budget_target_and_then_successor(self):
        self.cli('measure', '--run', self.run_id, '--candidate', 'baseline', '--dataset', 'dev', '--evaluation', 'base')
        document = c.read_yaml(self.batch / 'run.yaml')
        document['budgets']['researchers'] = 3
        document['compute']['target'] = {'mode': 'ssh', 'host': 'test-gpu'}
        (self.batch / 'run.yaml').write_text(yaml.safe_dump(document))
        self.scorer.write_text(self.scorer.read_text().replace('"score": weighted_tardiness,',
                                                               '"score": weighted_tardiness + 4,'))
        state_before = (self.batch / 'state.json').read_bytes()
        view = self.cli('status', self.run_id)
        self.assertEqual(view['changes'], dict(action='resume', run_yaml=True, benchmark_files=['env/evaluate.py'],
                                              successor_run=None))
        self.assertEqual(view['budgets']['researchers']['limit'], 1)
        self.assertEqual(view['compute_target'], {'mode': 'local'})
        self.assertEqual(view['evaluations']['total'], 1)
        self.assertEqual((self.batch / 'state.json').read_bytes(), state_before)
        self.assertFalse((self.batch.parent / '002').exists())

        child = self.cli('run', 'resume', self.run_id)['run_id']
        old = self.cli('status', self.run_id)
        self.assertEqual(old['evaluations']['total'], 1)
        self.assertEqual(old['changes']['action'], 'inspect_successor')
        self.assertEqual(old['changes']['successor_run'], child)
        new = self.cli('status', child)
        self.assertEqual(new['changes']['action'], 'none')
        self.assertEqual(new['budgets']['researchers']['limit'], 3)
        self.assertEqual(new['compute_target']['host'], 'test-gpu')
        self.assertFalse((self.batch.parent / '003').exists())

    def test_roster_shows_assignments_before_start_and_charges_only_researcher_requests(self):
        path = self.batch / 'run.yaml'
        doc = c.read_yaml(path)
        doc.pop('agent')
        for key in ('researchers', 'rounds_per_researcher', 'session_wall_s'):
            doc['budgets'].pop(key)
        assignment = dict(model='gpt-6.1-sol', reasoning_effort='high', instructions='Use the baseline.',
                          rounds=2, session_wall_s=120, evaluation_calls=3)
        doc['researchers'] = {'r1': assignment, 'r2': assignment.copy()}
        path.write_text(yaml.safe_dump(doc))
        self.cli('run', 'resume', self.run_id)
        self.cli('measure', '--run', self.run_id, '--candidate', 'baseline', '--dataset', 'dev',
                 '--evaluation', 'baseline')
        before = self.cli('status', self.run_id)
        self.assertEqual(before['budgets']['researchers'], dict(limit=2, used=0, reserved=0, remaining=2))
        for row in before['researchers']:
            self.assertEqual(row['status'], 'not_started')
            self.assertEqual(row['remaining_rounds'], 2)
            self.assertEqual(row['assignment'], assignment)
            self.assertEqual(row['evaluation_calls'], dict(limit=3, used=0, reserved=0, remaining=3))

        ideas = 'research/ideas/seed.json'
        c.write_json(self.batch / ideas, dict(schema_version=1, ideas=[dict(
            idea_id='fifo', hypothesis='Compare FIFO', mechanism='Preserve order',
            first_change='Apply FIFO', risks='Miss deadlines', source_refs=[])]))
        self.cli('run', 'deliver', self.run_id, 'ideas', ideas, '--module', 'ideas')
        session = self.cli('research', self.run_id, '--actor', 'r1', '--idea', 'fifo')
        self.cli('run', 'activate-session', self.run_id, '--actor', 'r1', '--native-id', 'test-native')
        source = 'research/drafts/' + session['session_id'] + '/fifo.py'
        (self.batch / source).write_text('def solve(case):\n    return {"order": [j["id"] for j in case["jobs"]]}\n')
        measured = self.cli('session', 'evaluate', '--source', source, '--id', 'fifo', '--dataset', 'dev',
                            env=session['environment'])
        after = self.cli('status', self.run_id)
        self.assertEqual(after['budgets']['researchers'], dict(limit=2, used=1, reserved=0, remaining=1))
        self.assertEqual(after['budgets']['evaluation_calls']['used'], 2)
        active, waiting = after['researchers']
        self.assertEqual(active['actor'], 'r1')
        self.assertEqual(active['remaining_rounds'], 1)
        self.assertEqual(active['evaluation_calls'], dict(limit=3, used=1, reserved=0, remaining=2))
        self.assertEqual(waiting['actor'], 'r2')
        self.assertEqual(waiting['evaluation_calls'], dict(limit=3, used=0, reserved=0, remaining=3))

        checkpoint = 'research/inbox/end.json'
        c.write_json(self.batch / checkpoint, dict(id='end', session_id=session['session_id'],
                     candidate_id='fifo', evidence_ids=[measured['evaluation_id']], learned='Tested FIFO.',
                     failed_or_uncertain='Only one case.', next_iteration_id=None))
        self.cli('session', 'record', 'checkpoint', checkpoint, env=session['environment'])
        self.cli('run', 'end-session', self.run_id, '--actor', 'r1', '--status', 'completed')
        del doc['researchers']['r1']
        path.write_text(yaml.safe_dump(doc))
        self.cli('run', 'resume', self.run_id)
        revised = self.cli('status', self.run_id)
        retired = revised['researchers'][0]
        self.assertEqual(retired['status'], 'completed')
        self.assertIsNone(retired['assignment'])
        self.assertEqual(retired['remaining_rounds'], 0)
        self.assertEqual(retired['session_assignment'], assignment)
        self.assertEqual(retired['evaluation_calls'], dict(limit=0, used=1, reserved=0, remaining=0))
        self.assertEqual(revised['budgets']['researchers'], dict(limit=1, used=0, reserved=0, remaining=1))

    def test_external_scorer_uses_frozen_override_until_working_source_changes(self):
        override = self.project / 'override.py'
        override.write_text(self.scorer.read_text().replace('"score": weighted_tardiness,',
                                                            '"score": weighted_tardiness + 2,'))
        self.cli('run', 'resume', self.run_id, '--scorer', str(override))
        self.assertEqual(self.cli('status', self.run_id)['changes']['action'], 'none')
        self.scorer.write_text('# edited explicitly\n' + self.scorer.read_text())
        self.assertEqual(self.cli('status', self.run_id)['changes']['benchmark_files'], ['env/evaluate.py'])
        (self.batch / 'run.yaml').write_text('incomplete: [\n')
        view = self.cli('status', self.run_id)
        self.assertEqual(view['changes']['action'], 'review_run_yaml')
        self.assertEqual(view['budgets']['researchers']['limit'], 1)
