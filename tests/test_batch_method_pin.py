"""A batch and its research workers keep the engine selected at initialization."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

from test_contracts import PACKAGE_ROOT


class BatchMethodPinTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.engine = self.root/'engine'
        self.project = self.root/'project'
        self.project.mkdir()
        shutil.copytree(PACKAGE_ROOT/'src', self.engine/'src', ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(PACKAGE_ROOT/'.agents/skills', self.engine/'.agents/skills')
        self.git('init', '-q')
        self.git('add', 'src', '.agents/skills')
        self.git('-c', 'user.name=fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'engine')
        self.commit = self.git('rev-parse', 'HEAD')
        self.method = {'commit': self.commit, 'ref': 'baseline/v1'}
        self.run = 'test/001'
        self.batch = self.project/'runs'/self.run

        self.cli('benchmark', 'init', 'scheduling')
        package = self.project/'benchmarks/scheduling'
        fixture = PACKAGE_ROOT/'tests/fixtures/weighted-tardiness'
        (package/'task.md').write_text('---\nobjective: {name: weighted_tardiness, direction: minimize}\n---\n'
                                       + (fixture/'task.md').read_text())
        shutil.copyfile(fixture/'benchmark/baseline.py', package/'know/baseline.py')
        shutil.copyfile(fixture/'benchmark/evaluate.py', package/'env/evaluate.py')
        self.scorer = package/'env/evaluate.py'
        case = json.loads((fixture/'benchmark/fixtures.json').read_text())['valid'][0]['case']
        (package/'data/dev.jsonl').write_text(json.dumps({'case_id': 'sample', 'input': case}) + '\n')
        shutil.copyfile(PACKAGE_ROOT/'examples/autoresearch.yaml', self.project/'settings.yaml')
        self.init = ('run', 'init', self.run, '--benchmark', 'scheduling', '--config', 'settings.yaml')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.engine), *args], text=True).strip()

    def cli(self, *args, commit=True, fail=False):
        env = {k: v for k, v in os.environ.items() if not k.startswith('ANYSOLVERS_')}
        env.update(ANYSOLVERS_PROJECT_ROOT=str(self.project), ANYSOLVERS_ENGINE_ROOT=str(self.engine),
                   ANYSOLVERS_METHOD_HOME=str(self.root/'methods'))
        if commit:
            env['ANYSOLVERS_METHOD_COMMIT'] = self.commit if commit is True else commit
            env['ANYSOLVERS_METHOD_REF'] = self.method['ref']
        result = subprocess.run([sys.executable, '-B', str(self.engine/'src/anysolvers/cli.py'), *args], cwd=self.project,
                                env=env, capture_output=True, text=True, timeout=15)
        if fail:
            self.assertNotEqual(result.returncode, 0, args)
            return result.stderr
        self.assertEqual(result.returncode, 0, (args, result.stderr))
        return json.loads(result.stdout)

    def test_worker_handoffs_and_scorer_successor_inherit_method(self):
        self.assertEqual(self.cli(*self.init)['method'], self.method)
        self.assertEqual(json.loads((self.batch/'method.json').read_text()), self.method)
        path = 'research/ideas/start.json'
        (self.batch/path).write_text(json.dumps(dict(schema_version=1, ideas=[dict(
            idea_id='order', hypothesis='Compare orders', mechanism='Change sequence',
            first_change='Reverse the order', risks='Cost may increase', source_refs=[])])))
        self.cli('run', 'deliver', self.run, 'ideas', path, '--module', 'ideas')
        for receipt in [
            self.cli('research', self.run, '--actor', 'r1', '--idea', 'order'),
            self.cli('run', 'activate-session', self.run, '--actor', 'r1', '--native-id', 'fixture'),
            self.cli('run', 'resume-session', self.run, '--actor', 'r1', '--native-id', 'replacement'),
        ]:
            env = receipt['environment']
            self.assertEqual(env['ANYSOLVERS_METHOD_COMMIT'], self.commit)
            self.assertEqual(env['ANYSOLVERS_ENGINE_ROOT'], str(self.engine))
            self.assertEqual(env['ANYSOLVERS_METHOD_HOME'], str(self.root/'methods'))
            self.assertEqual(env['ANYSOLVERS_METHOD_REF'], self.method['ref'])
        document = self.batch/'run.yaml'
        accepted = document.read_text()
        document.write_text(accepted + '\ndataset_strategy: feedback-challenges\n')
        self.assertIn('end active research sessions', self.cli('run', 'resume', self.run, fail=True))
        document.write_text(accepted)
        self.scorer.write_text(self.scorer.read_text() + '\nnew_scorer_version = 2\n')
        successor = self.cli('run', 'resume', self.run)
        self.assertEqual(successor['run_id'], 'test/002')
        self.assertEqual(self.cli('status', successor['run_id'])['method'], self.method)
        self.assertEqual(self.cli('status', self.run)['method'], self.method)
        state = (self.batch/'state.json').read_bytes()
        self.assertIn('pinned', self.cli('run', 'resume', self.run, commit='a'*40, fail=True))
        self.assertEqual((self.batch/'state.json').read_bytes(), state)

    def test_git_checkout_and_declarative_dataset_strategy(self):
        settings = self.project/'settings.yaml'
        settings.write_text(settings.read_text() + '\ndataset_strategy: feedback-challenges\n')
        self.cli(*self.init)
        cfg = self.cli('run', 'config', self.run)
        self.assertEqual(cfg['method_commit'], self.commit)
        self.assertEqual(cfg['_pins'], {})
        self.assertTrue(cfg['modules']['datasets']['capabilities']['candidate_feedback'])
        for entry in cfg['modules'].values():
            self.assertTrue(all(path.endswith('.json') for path in entry['resources']))

        path = self.batch/'run.yaml'
        document = yaml.safe_load(path.read_text())
        document['dataset_strategy'] = 'stratified-holdout'
        path.write_text(yaml.safe_dump(document))
        self.cli('run', 'resume', self.run)
        updated = self.cli('run', 'config', self.run)
        self.assertEqual(updated['modules']['datasets']['id'], 'stratified-holdout')
        self.assertNotEqual(cfg['implementation_sha'], updated['implementation_sha'])
        self.cli('run', 'bind', self.run, 'datasets', 'feedback-challenges')
        document = yaml.safe_load(path.read_text())
        self.assertEqual(document['dataset_strategy'], 'feedback-challenges')
        self.assertNotIn('modules', document)
        self.assertTrue(self.cli('run', 'check', self.run)['ok'])
        self.assertIn('method fork', self.cli('run', 'bind', self.run, 'evaluation', 'queued-python', fail=True))
        document['modules'] = {'evaluation': {'use': 'queued-python'}}
        path.write_text(yaml.safe_dump(document))
        self.assertIn('Git-pinned', self.cli('run', 'resume', self.run, fail=True))
        document.pop('modules')
        path.write_text(yaml.safe_dump(document))

        source = self.engine/'src/anysolvers/evaluation/retention.py'
        source.write_text(source.read_text() + '\n# edited after the commit\n')
        self.assertIn('pinned method checkout has changed', self.cli('run', 'check', self.run, fail=True))
        self.assertIn('pinned method checkout has changed', self.cli('run', 'resume', self.run, fail=True))

    def test_legacy_adopts_only_on_successful_resume_and_recovers_missing_marker(self):
        self.cli(*self.init, commit=False)
        unpinned = self.cli('run', 'config', self.run, commit=False)
        self.assertNotIn('method_commit', unpinned)
        self.assertIn('src/anysolvers/legacy/schemas.json', unpinned['_pins'])
        path = self.batch/'method.json'
        self.assertFalse(path.exists())
        self.cli('status', self.run)
        self.assertFalse(path.exists())
        document = self.batch/'run.yaml'
        saved = document.read_text()
        invalid = yaml.safe_load(saved)
        invalid['researchers']['r1']['rounds'] = -1
        document.write_text(yaml.safe_dump(invalid))
        self.cli('run', 'resume', self.run, fail=True)
        self.assertFalse(path.exists())
        document.write_text(saved)
        self.assertEqual(self.cli('run', 'resume', self.run)['method'], self.method)
        path.unlink()
        self.cli('run', 'resume', self.run)
        self.assertEqual(json.loads(path.read_text()), self.method)
        path.write_text(json.dumps({'commit': '1'*40}))
        self.assertIn('differs', self.cli('run', 'check', self.run, fail=True))

    def test_older_file_lock_rejects_another_checkout_even_without_method_environment(self):
        settings = self.project/'settings.yaml'
        settings.write_text(settings.read_text() + '\nmodules:\n  datasets: {use: stratified-holdout}\n')
        self.cli(*self.init)
        cfg = self.cli('run', 'config', self.run, commit=False)
        self.assertNotIn('method_commit', cfg)
        self.assertTrue(cfg['_pins'])
        original = (self.batch/'state.json').read_bytes()
        self.git('-c', 'user.name=fixture', '-c', 'user.email=fixture@example.invalid',
                 'commit', '--allow-empty', '-qm', 'different method with identical files')
        for command in ('check', 'resume'):
            with self.subTest(command=command):
                error = self.cli('run', command, self.run, commit=False, fail=True)
                self.assertIn('differs from the executing Git checkout', error)
                self.assertEqual(original, (self.batch/'state.json').read_bytes())
