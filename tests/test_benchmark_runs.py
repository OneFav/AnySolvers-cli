"""Exercise portable inputs and independent research settings through the public CLI."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv
from unittest.mock import patch

import yaml

from test_contracts import PACKAGE_ROOT
from anysolvers.core import common


class BenchmarkRuns(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        method_home = patch.dict(os.environ, ANYSOLVERS_METHOD_HOME=str(self.project/'method-store'))
        method_home.start()
        self.addCleanup(method_home.stop)
        package = self.project / 'benchmarks' / 'scheduling'
        self.package = package
        self.cli('benchmark', 'init', 'scheduling')
        fixtures = PACKAGE_ROOT / 'tests/fixtures/weighted-tardiness'
        (package / 'task.md').write_text(
            '---\nobjective: {name: weighted_tardiness, direction: minimize}\n---\n'
            + (fixtures/'task.md').read_text())
        shutil.copyfile(fixtures/'benchmark/baseline.py', package/'know/baseline.py')
        shutil.copyfile(fixtures/'benchmark/evaluate.py', package/'env/evaluate.py')
        case = common.read_json(fixtures/'benchmark/fixtures.json')['valid'][0]['case']
        (package/'data/dev.jsonl').write_text(json.dumps({'case_id': 'sample', 'input': case}) + '\n')
        self.profile = self.project / 'settings.yaml'
        # Cover the pre-roster v9 document through public creation and resume.
        legacy = common.read_yaml(PACKAGE_ROOT / 'tests/fixtures/smoke.yaml')
        del legacy['task']
        legacy.update(schema_version=9, purpose='research', final={'authorized': False})
        legacy['compute']['target'] = {'mode': 'local'}
        legacy['budgets'].update(researchers=1, rounds_per_researcher=1)
        self.profile.write_text(yaml.safe_dump(legacy))

    def cli(self, *args, fail=False, env=None):
        result = subprocess.run([sys.executable, '-B', str(PACKAGE_ROOT/'anysolv.py'), *args],
            env={**os.environ, 'ANYSOLVERS_PROJECT_ROOT': str(self.project),
                 'ANYSOLVERS_ENGINE_ROOT': str(PACKAGE_ROOT), 'ANYSOLVERS_SSH_HOST': '', **(env or {})},
            cwd=self.project, text=True, capture_output=True, timeout=30)
        if fail:
            self.assertNotEqual(result.returncode, 0, args)
            return result.stderr
        self.assertEqual(result.returncode, 0, (args, result.stderr))
        return json.loads(result.stdout)

    def test_invalid_first_init_leaves_no_study_and_retries_cleanly(self):
        init = ('run', 'init', 'trial', '--config', 'settings.yaml', '--benchmark')
        self.assertIn('benchmark directory', self.cli(*init, 'nonexistent', fail=True))
        directory = self.project / 'runs/trial'
        self.assertFalse(directory.exists())
        dev = self.package/'data/dev.jsonl'
        original = dev.read_bytes()
        dev.write_text('invalid json')
        self.cli(*init, 'scheduling', fail=True)
        self.assertFalse(directory.exists())
        self.assertIn('--benchmark', self.cli('run', 'init', 'trial', fail=True))
        directory.mkdir(parents=True)
        self.assertIn('--benchmark', self.cli('run', 'init', 'trial', fail=True))
        dev.write_bytes(original)
        self.assertEqual(self.cli(*init, 'scheduling')['run_id'], 'trial/001')

    def test_first_init_checks_only_the_frozen_package_and_publishes_after_config_validation(self):
        init = ('run', 'init', 'trial', '--config', 'settings.yaml', '--benchmark', 'scheduling')
        study = self.project/'runs/trial'
        scorer = self.package/'env/evaluate.py'
        source = scorer.read_text()
        (self.package/'lookup.txt').write_text('not included in the frozen benchmark')
        scorer.write_text(source + "\nfrom pathlib import Path\n"
                          "Path(__file__).resolve().parents[1].joinpath('lookup.txt').read_text()\n")
        self.assertIn('lookup.txt', self.cli(*init, fail=True))
        self.assertFalse(study.exists())

        checks = self.project/'validated.txt'
        scorer.write_text(source + f"\nwith open({str(checks)!r}, 'a') as log:\n    print(__file__, file=log)\n")
        settings = common.read_yaml(self.profile)
        settings['final']['authorized'] = True
        self.profile.write_text(yaml.safe_dump(settings))
        self.assertIn('requires a shared final dataset', self.cli(*init, fail=True))
        self.assertFalse(study.exists())
        settings['final']['authorized'] = False
        self.profile.write_text(yaml.safe_dump(settings))
        receipt = self.cli(*init)
        self.assertEqual(receipt['config'], 'runs/trial/001/run.yaml')
        checked = checks.read_text().splitlines()
        self.assertEqual(len(checked), 2)  # Exactly once on each attempt.
        self.assertTrue(all('.benchmarks' in Path(path).parts for path in checked))
        cfg = self.cli('run', 'config', receipt['run_id'])
        self.assertTrue((self.project/cfg['task']['path']).is_file())
        self.assertTrue((study/'001/method.json').is_file())

    def test_first_init_preserves_a_study_created_during_validation(self):
        study = self.project/'runs/trial'
        marker = study/'author-note.md'
        scorer = self.package/'env/evaluate.py'
        scorer.write_text(scorer.read_text() + f"\nfrom pathlib import Path\n"
                          f"study = Path({str(study)!r})\nstudy.mkdir()\n"
                          f"study.joinpath({marker.name!r}).write_text('keep')\n")
        error = self.cli('run', 'init', 'trial', '--benchmark', 'scheduling',
                         '--config', 'settings.yaml', fail=True)
        self.assertIn('study created during initialization', error)
        self.assertEqual(list(study.iterdir()), [marker])
        self.assertEqual(marker.read_text(), 'keep')

    def test_root_package_with_explicit_task_id(self):
        project = self.project / 'My_Project'
        self.package.rename(project)
        self.project = project
        self.assertTrue(self.cli('benchmark', 'check', '.')['ok'])
        init = ('run', 'init', 'trial', '--benchmark', '.', '--plan', 'examples/autoresearch.yaml')
        self.assertIn('task_id in task.md', self.cli(*init, fail=True))
        task = project / 'task.md'
        task.write_text(task.read_text().replace('---\n', '---\ntask_id: my-project\n', 1))
        self.assertEqual(self.cli('benchmark', 'check', '.', '--validate')['task_id'], 'my-project')
        self.assertEqual(self.cli(*init)['benchmark']['path'], '.')
        self.assertEqual(self.cli('run', 'config', 'trial/001')['task']['task_id'], 'my-project')

    def task_environment(self):
        environment = self.project / 'task env'
        venv.EnvBuilder(symlinks=True).create(environment)
        python = environment / 'bin/python'
        site_packages = subprocess.check_output(
            [str(python), '-c', 'import sysconfig; print(sysconfig.get_path("purelib"))'], text=True).strip()
        return python, Path(site_packages)

    def test_task_python_imports_its_own_modules_with_or_without_safe_path(self):
        python, site_packages = self.task_environment()
        (site_packages / 'runner.py').write_text('task_runner = True\n')
        extras = self.project / 'task modules'
        extras.mkdir()
        (extras / 'cli.py').write_text('task_cli = True\n')
        scorer = self.package / 'env/evaluate.py'
        (scorer.parent / 'helper.py').write_text('from runner import task_runner\nfrom cli import task_cli\n')
        scorer.write_text('from .helper import task_runner, task_cli\n' + scorer.read_text())
        for safe_path in ('', '1'):
            with self.subTest(safe_path=safe_path):
                env = {'PYTHONSAFEPATH': safe_path, 'PYTHONPATH': os.pathsep.join(map(str, (extras, PACKAGE_ROOT)))}
                self.assertTrue(self.cli('benchmark', 'check', 'scheduling', '--validate',
                                         '--python', str(python), env=env)['ok'])

    def test_local_task_python_checks_rules_measures_baseline_and_runs_command_candidate(self):
        python, site_packages = self.task_environment()
        (site_packages / 'task_dependency.py').write_text('value = 7\n')
        for path in (self.package / 'env/evaluate.py', self.package / 'know/baseline.py'):
            path.write_text('import task_dependency\n' + path.read_text())
        fixture = PACKAGE_ROOT / 'tests/fixtures/weighted-tardiness/benchmark/fixtures.json'
        shutil.copyfile(fixture, self.package / 'env/fixtures.json')
        self.assertTrue(self.cli('benchmark', 'check', 'scheduling', '--validate', '--python', str(python))['ok'])
        target = dict(mode='local', python=str(python))
        settings = common.read_yaml(self.profile)
        settings['compute']['target'] = target
        self.profile.write_text(yaml.safe_dump(settings))
        batch = self.cli('run', 'init', 'trial', '--benchmark', 'scheduling', '--config', 'settings.yaml')['run_id']
        baseline = self.cli('measure', '--run', batch, '--dataset', 'dev', '--candidate', 'baseline',
                            '--evaluation', 'baseline-dev')
        self.assertTrue(baseline['all_valid'], baseline)
        details = self.cli('measure', '--run', batch, '--details', 'baseline-dev')
        self.assertEqual(details['summary']['execution'], target)

        idea = 'research/ideas/idea.json'
        common.write_json(self.project / 'runs' / batch / idea, {'schema_version': 1, 'ideas': [{
            'idea_id': 'fifo', 'hypothesis': 'Keep input order', 'mechanism': 'FIFO',
            'first_change': 'Use input order', 'risks': 'Late jobs', 'source_refs': []}]})
        self.cli('run', 'deliver', batch, 'ideas', idea, '--module', 'ideas')
        session = self.cli('research', batch, '--actor', 'r1', '--idea', 'fifo')
        self.cli('run', 'activate-session', batch, '--actor', 'r1', '--native-id', 'test-native')
        (Path(session['working_directory']) / 'solve.py').write_text(
            'import task_dependency, json, sys\n'
            'print(json.dumps({"order": [j["id"] for j in json.load(sys.stdin)["jobs"]]}))\n')
        result = self.cli('eva', 'solve.py', env=session['environment'])
        self.assertEqual(result['valid_cases'], 1, result)

    def test_same_problem_independent_settings_and_ideas(self):
        initial_files = {p: p.read_bytes() for p in self.package.rglob('*') if p.is_file()}
        create = ('run', 'init', 'trial', '--benchmark', 'scheduling', '--config', 'settings.yaml')
        first = self.cli(*create)
        profile = common.read_yaml(self.profile)
        profile['agent']['defaults']['model'] = 'second-run-model'
        profile['budgets']['rounds_per_researcher'] = 3
        profile['compute']['trace_retention'] = 'full'
        self.profile.write_text(yaml.safe_dump(profile))
        second = self.cli(*create, '--new-batch')
        self.profile.unlink()
        self.assertEqual((first['run_id'], second['run_id']), ('trial/001', 'trial/002'))
        self.assertEqual(first['benchmark'], second['benchmark'])

        a = self.cli('run', 'config', 'trial/001')
        b = self.cli('run', 'config', 'trial/002')
        self.assertNotEqual(a['agent']['profiles']['research']['model'], b['agent']['profiles']['research']['model'])
        self.assertEqual(a['modules']['evaluation']['params']['trace_retention'], 'summary')
        self.assertEqual(b['modules']['evaluation']['params']['trace_retention'], 'full')
        self.assertEqual((a['budgets']['rounds_per_researcher'], b['budgets']['rounds_per_researcher']), (1, 3))
        self.assertEqual(self.cli('run', 'resources', 'trial/002')['dataset_counts'], {'dev': 1})

        folder = self.project / 'runs/trial/001'
        seeds = 'research/ideas/seed.json'
        common.write_json(folder / seeds, {'schema_version': 1, 'ideas': [{
            'idea_id':'earliest', 'hypothesis':'Early deadlines may reduce lateness',
            'mechanism':'Order jobs by deadline', 'first_change':'Sort by deadline',
            'risks':'May delay costly jobs', 'source_refs':[]}]})
        self.cli('run', 'deliver', 'trial/001', 'ideas', seeds, '--module', 'ideas')
        self.assertIn('seed', common.read_json(folder/'state.json')['deliveries']['ideas'])
        self.assertFalse(common.read_json(self.project/'runs/trial/002/state.json')['deliveries']['ideas'])
        self.assertTrue(self.cli('run', 'check', 'trial/001')['ok'])
        score = self.cli('measure', '--run', 'trial/001', '--candidate', 'baseline',
                         '--dataset', 'dev', '--evaluation', 'public-baseline')
        self.assertTrue(score['all_valid'])
        self.assertEqual(initial_files, {p: p.read_bytes() for p in self.package.rglob('*') if p.is_file()})

    def test_named_roster_template_and_cli_budget_overrides(self):
        settings = common.read_yaml(PACKAGE_ROOT / 'examples/autoresearch.yaml')
        create = ('run', 'init', 'named', '--benchmark', 'scheduling', '--plan', 'examples/autoresearch.yaml',
                  '--researchers', '2', '--rounds', '3')
        self.cli(*create)
        document = common.read_yaml(self.project/'runs/named/001/run.yaml')
        self.assertNotIn('agent', document)
        self.assertNotIn('researchers', document['budgets'])
        self.assertEqual(len(document['researchers']), 2)
        original = next(iter(settings['researchers'].values()))
        for member in document['researchers'].values():
            self.assertEqual(member, dict(original, rounds=3))
        cfg = self.cli('run', 'config', 'named/001')
        self.assertEqual(cfg['researchers'], document['researchers'])
        self.assertEqual(cfg['budgets']['researchers'], 2)
        self.assertEqual(self.cli(*create)['run_id'], 'named/001')

    def test_project_plan_copied_into_each_batch(self):
        settings = common.read_yaml(PACKAGE_ROOT/'examples/autoresearch.yaml')
        settings['benchmark'] = 'scheduling'
        plan = self.project/'plans/fast-search.yaml'
        plan.parent.mkdir()
        plan.write_text(yaml.safe_dump(settings))
        self.cli('run', 'init', 'planned', '--plan', 'fast-search')
        first = self.project/'runs/planned/001/run.yaml'
        first_bytes = first.read_bytes()
        settings['researchers']['r1']['evaluation_calls'] = 7
        plan.write_text(yaml.safe_dump(settings))
        self.cli('run', 'init', 'planned', '--new-batch', '--plan', 'plans/fast-search.yaml')
        plan.unlink()
        self.assertTrue(self.cli('run', 'resume', 'planned/001')['resumed'])
        self.assertEqual(first.read_bytes(), first_bytes)
        for run_id, budget in [('planned/001', None), ('planned/002', 7)]:
            cfg = self.cli('run', 'config', run_id)
            self.assertEqual(cfg['researchers']['r1']['evaluation_calls'], budget)

    def test_plan_selection_errors_and_legacy_example(self):
        create = ('run', 'init', 'selection', '--benchmark', 'scheduling')
        self.assertIn('not allowed with argument', self.cli(*create, '--plan', 'fast',
                                                            '--config', 'settings.yaml', fail=True))
        self.assertIn('plans/missing.yaml', self.cli(*create, '--plan', 'missing', fail=True))
        self.assertIn('contained relative path', self.cli(*create, '--plan', '../escape.yaml', fail=True))
        self.assertIn('researchers roster', self.cli(*create, '--plan', 'settings.yaml', fail=True))
        settings = common.read_yaml(PACKAGE_ROOT / 'examples/autoresearch.yaml')
        settings['modules'] = {'datasets': {'use': 'stratified-holdout'}}
        (self.project / 'bindings.yaml').write_text(yaml.safe_dump(settings))
        self.assertIn('dataset_strategy', self.cli(*create, '--plan', 'bindings.yaml', fail=True))
        self.assertFalse((self.project/'runs/selection').exists())
        self.assertEqual(self.cli(*create, '--config', 'configs/autoresearch.yaml')['run_id'], 'selection/001')

    def test_run_draft_and_frozen_benchmark(self):
        document = common.read_yaml(self.profile)
        document['benchmark'] = 'benchmarks/scheduling'
        draft = self.project / 'runs/experiment/001/run.yaml'
        draft.parent.mkdir(parents=True)
        draft.write_text(yaml.safe_dump(document))
        self.cli('run', 'init', 'experiment/001')
        document['budgets']['researchers'] = 2
        draft.write_text(yaml.safe_dump(document))
        self.cli('run', 'resume', 'experiment/001')
        self.assertEqual(self.cli('run', 'config', 'experiment/001')['budgets']['researchers'], 2)
        scorer = self.package / 'env/evaluate.py'
        self.assertTrue(self.cli('run', 'resume', 'experiment/001', '--scorer', str(scorer))['resumed'])
        baseline = self.package / 'know/baseline.py'
        baseline.write_bytes(baseline.read_bytes() + b'\n# changed\n')
        self.assertTrue(self.cli('run', 'check', 'experiment/001')['ok'])
        self.assertIn('non-scorer benchmark inputs', self.cli('run', 'resume', 'experiment/001', fail=True))

    def test_online_environment_consumes_a_seed_locally_and_in_a_staged_worker(self):
        (self.package/'task.md').write_text(
            '---\nobjective: {name: hits, direction: maximize}\n'
            'protocol: {kind: episode, max_steps: 1, action_wall_s: 2}\n---\n'
            'Return the value shown by the generated environment.')
        (self.package/'data/dev.jsonl').write_text('{"case_id":"seeded","input":{"seed":3}}\n')
        (self.package/'env/env.py').write_text('def generate(seed):\n    return seed * 2\n')
        (self.package/'env/score-scale.txt').write_text('7')
        (self.package/'env/evaluate.py').write_text("""from pathlib import Path
from .env import generate

def validate_input(case):
    int(Path(__file__).with_name('score-scale.txt').read_text())
    if type(case['seed']) is not int:
        raise ValueError('expected seed')

def reset(case):
    value = generate(case['seed'])
    return value, {'value': value}

def step(value, action):
    return int(action == value), {}, True

def score_episode(hits, trace, case):
    return {'score': hits * int(Path(__file__).with_name('score-scale.txt').read_text()), 'metrics': {}}
""")
        (self.package/'know/baseline.py').write_text("""import os
def solve(observation):
    assert not any(k.startswith('ANYSOLVERS_') for k in os.environ)
    assert 'EXAMPLE_AUTH_TOKEN' not in os.environ
    assert os.environ['OMP_NUM_THREADS'] == '2'
    return observation['value']
""")
        self.cli('benchmark', 'check', 'scheduling', '--validate', '--python', sys.executable)
        self.cli('run', 'init', 'online', '--benchmark', 'scheduling', '--config', 'settings.yaml')
        measure = ('measure', '--run', 'online/001', '--dataset', 'dev', '--candidate', 'baseline')
        from test_ssh_execution import local_ssh_environment
        env = local_ssh_environment(self.project)
        env.update(ANYSOLVERS_SSH_HOST='ignored-host', ANYSOLVERS_SSH_PYTHON='/ignored/python',
                   EXAMPLE_AUTH_TOKEN='test-only', OMP_NUM_THREADS='2')
        self.assertEqual(self.cli(*measure, '--evaluation', 'local', env=env)['score'], 7)
        local = self.cli('measure', '--run', 'online/001', '--details', 'local')
        self.assertEqual(local['summary']['execution'], {'mode': 'local'})

        path = self.project / 'runs/online/001/run.yaml'
        document = common.read_yaml(path)
        target = dict(mode='ssh', host='fixture', python=sys.executable)
        document['compute']['target'] = target
        path.write_text(yaml.safe_dump(document))
        self.cli('run', 'resume', 'online/001')
        result = self.cli(*measure, '--evaluation', 'staged', env=env)
        self.assertEqual(result['score'], 7, result)
        details = self.cli('measure', '--run', 'online/001', '--details', 'staged')
        self.assertEqual(details['summary']['execution'], target)

    def test_researcher_preflight_and_measurement_share_the_yaml_target(self):
        from test_ssh_execution import local_ssh_environment

        settings = common.read_yaml(self.profile)
        target = dict(mode='ssh', host='fixture', python=sys.executable)
        settings['compute']['target'] = target
        self.profile.write_text(yaml.safe_dump(settings))
        self.cli('run', 'init', 'trial', '--benchmark', 'scheduling', '--config', 'settings.yaml')
        directory = self.project / 'runs/trial/001'
        idea_path = 'research/ideas/idea.json'
        common.write_json(directory / idea_path, {'schema_version': 1, 'ideas': [{
            'idea_id': 'fifo', 'hypothesis': 'Preserve queue order', 'mechanism': 'FIFO',
            'first_change': 'Use input order', 'risks': 'Late jobs', 'source_refs': []}]})
        self.cli('run', 'deliver', 'trial/001', 'ideas', idea_path, '--module', 'ideas')
        session = self.cli('research', 'trial/001', '--actor', 'r1', '--idea', 'fifo')
        self.cli('run', 'activate-session', 'trial/001', '--actor', 'r1', '--native-id', 'test-native')
        (Path(session['working_directory'])/'fifo.py').write_text(
            'import json, sys\nprint(json.dumps({"order": [j["id"] for j in json.load(sys.stdin)["jobs"]]}))\n')
        env = {**local_ssh_environment(self.project), **session['environment'],
               'ANYSOLVERS_SSH_HOST': 'ignored-host', 'ANYSOLVERS_SSH_PYTHON': '/ignored/python'}
        result = self.cli('eva', 'fifo.py', env=env)
        self.assertEqual(result['valid_cases'], 1, result)
        details = self.cli('measure', '--run', 'trial/001', '--details', result['evaluation_id'])
        self.assertEqual(details['summary']['execution'], target)
