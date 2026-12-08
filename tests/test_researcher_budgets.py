"""Personal assignments and batch-wide evaluation accounting at the public entry points."""
import datetime as dt
import unittest

import yaml

import test_benchmark_runs as fixtures
from anysolvers.research import sessions
from anysolvers.core import common as c


class NamedResearcherTests(unittest.TestCase):
    cli = fixtures.BenchmarkRuns.cli

    def setUp(self):
        fixtures.BenchmarkRuns.setUp(self)
        self.run_id = 'named/001'
        self.batch = self.project / 'runs' / self.run_id
        self.doc = c.read_yaml(self.profile)
        self.doc.pop('agent', None)
        for key in ('researchers', 'rounds_per_researcher', 'session_wall_s'):
            self.doc['budgets'].pop(key, None)
        self.doc['budgets']['evaluation_calls'] = 5
        self.assignment = dict(model='gpt-6.1-sol', reasoning_effort='medium',
                               instructions='Always describe one failure case.', rounds=1,
                               session_wall_s=300, evaluation_calls=1)
        self.doc['researchers'] = {'alice': self.assignment, 'bob': dict(self.assignment, session_wall_s=600)}
        self.profile.write_text(yaml.safe_dump(self.doc))
        self.cli('run', 'init', 'named', '--benchmark', 'scheduling', '--config', 'settings.yaml')
        path = 'research/ideas/start.json'
        c.write_json(self.batch / path, {'schema_version': 1, 'ideas': [{
            'idea_id': 'order', 'hypothesis': 'Preserve the given job order.', 'mechanism': 'FIFO',
            'first_change': 'Use input order', 'risks': 'Late jobs', 'source_refs': []}]})
        self.cli('run', 'deliver', self.run_id, 'ideas', path, '--module', 'ideas')

    def start(self, actor):
        session = self.cli('research', self.run_id, '--actor', actor, '--idea', 'order')
        self.cli('run', 'activate-session', self.run_id, '--actor', actor, '--native-id', 'native-' + actor)
        return session

    def test_registration_time_and_personal_calls_follow_the_named_actor(self):
        self.assertIn('unknown researcher', self.cli('research', self.run_id, '--actor', 'missing',
                                                    '--idea', 'order', fail=True))
        self.cli('measure', '--run', self.run_id, '--candidate', 'baseline', '--dataset', 'dev',
                 '--evaluation', 'baseline')
        alice = self.start('alice')
        bob = self.start('bob')
        self.assertEqual(alice['researcher'], self.assignment)
        self.assertEqual(alice['spawn_options'], dict(model='gpt-6.1-sol', reasoning_effort='medium', fork_turns='none'))
        env = alice['environment']
        view = self.cli('session', 'context', env=env)
        self.assertEqual(view['researcher'], self.assignment)
        self.assertEqual(view['remaining_evaluations'], 1)
        self.assertLessEqual(view['remaining_s'], 300)
        self.assertGreater(self.cli('session', 'context', env=bob['environment'])['remaining_s'], 300)

        def submit(session, name, *, fail=False):
            source = 'research/drafts/' + session['session_id'] + '/' + name + '.py'
            (self.batch / source).write_text('def solve(case):\n    return {"order": [job["id"] for job in case["jobs"]]}\n')
            return self.cli('session', 'evaluate', '--source', source, '--id', name,
                            '--dataset', 'dev', env=session['environment'], fail=fail)

        first = submit(alice, 'first')
        self.assertEqual(first, submit(alice, 'first'))
        self.assertIn('evaluation_calls', submit(alice, 'extra', fail=True))
        self.assertFalse((self.batch / 'research/candidates/extra').exists())
        self.assertEqual(self.cli('session', 'context', env=env)['remaining_evaluations'], 0)
        self.assertEqual(self.cli('session', 'context', env=bob['environment'])['remaining_evaluations'], 1)
        submit(bob, 'separate')

        # A resumed run may increase the ongoing personal call allowance. The
        # already launched native session retains its instructions and time limit.
        path = self.batch / 'run.yaml'
        document = c.read_yaml(path)
        document['researchers']['alice'].update(evaluation_calls=2, session_wall_s=1000, instructions='Revised task')
        path.write_text(yaml.safe_dump(document))
        self.cli('run', 'resume', self.run_id)
        view = self.cli('session', 'context', env=env)
        self.assertEqual(view['researcher'], self.assignment)
        self.assertEqual(view['remaining_evaluations'], 1)
        self.assertLessEqual(view['remaining_s'], 300)
        session = self.cli('run', 'resume-session', self.run_id, '--actor', 'alice', '--native-id', 'replacement')
        self.assertEqual(session['researcher'], self.assignment)
        end = dt.datetime.fromisoformat(session['activated_at']) + dt.timedelta(seconds=301)
        clock = sessions.research_time({'budgets': {'session_wall_s': 1000}},
                                       dict(session, evaluation_waits={}, preflight_waits={}), end.isoformat())
        self.assertTrue(clock['exhausted'])
        self.assertEqual(clock['remaining_s'], 0)

    def test_preview_matches_registration_and_active_researcher_cannot_be_removed(self):
        before = self.cli('run', 'launch-spec', '--run', self.run_id, '--module', 'research', '--actor', 'alice')
        session = self.start('alice')
        self.assertEqual(before['researcher'], session['researcher'])
        self.assertEqual(before['spawn_options'], session['spawn_options'])
        path = self.batch / 'run.yaml'
        document = c.read_yaml(path)
        del document['researchers']['alice']
        path.write_text(yaml.safe_dump(document))
        self.assertIn('active session', self.cli('run', 'resume', self.run_id, fail=True))
        self.assertEqual(self.cli('status', self.run_id)['researchers'][0]['assignment'], self.assignment)

    def test_new_round_requires_room_under_the_individual_round_limit(self):
        session = self.start('alice')
        sid = session['session_id']
        env = session['environment']
        path = 'research/selections/next.json'
        c.write_json(self.batch / path, dict(schema_version=1, iteration_id='next', author_session=sid,
                     parent_candidate=None, source_idea_ids=['order'], evidence_ids=[], history_iteration_ids=[],
                     observations='Observed input order', hypothesis='Reverse it', algorithm_changes=['Reverse order'],
                     expected_effect='Lower lateness', test_plan='Compare scores', risks=['Could regress'],
                     rationale='Try the alternate order'))
        self.cli('session', 'record', 'iteration', path, env=env)
        note = 'research/inbox/end.json'
        c.write_json(self.batch / note, dict(id='end', candidate_id=None, evidence_ids=[],
                     learned='A variant is ready', failed_or_uncertain='Untested', next_iteration_id='next'))
        self.cli('session', 'record', 'checkpoint', note, env=env)
        self.cli('run', 'end-session', self.run_id, '--actor', 'alice', '--status', 'completed')
        args = ('research', self.run_id, '--actor', 'alice', '--iteration', 'next')
        self.assertIn('round budget', self.cli(*args, fail=True))
        path = self.batch / 'run.yaml'
        document = c.read_yaml(path)
        document['researchers']['alice'].update(rounds=2, instructions='Test the alternate order.')
        path.write_text(yaml.safe_dump(document))
        self.cli('run', 'resume', self.run_id)
        next_round = self.cli(*args)
        self.assertEqual(next_round['generation'], 2)
        self.assertEqual(next_round['researcher']['instructions'], 'Test the alternate order.')
