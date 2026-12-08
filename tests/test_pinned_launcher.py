"""A Bash worker keeps its method when another shell changes the default."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_contracts import PACKAGE_ROOT


class PinnedLauncherTests(unittest.TestCase):
    def test_default_switch_and_fresh_worker_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            area = Path(tmp).resolve()
            project = area / 'project'
            project.mkdir()
            base = {k: v for k, v in os.environ.items() if not k.startswith('ANYSOLVERS_')}
            base.update(ANYSOLVERS_METHOD_HOME=str(area / 'methods'), ANYSOLVERS_PROJECT_ROOT=str(project))
            # Deploy this checkout's two launcher modules outside the source
            # tree, as in a non-editable installation.
            installed = area / 'installed'
            installed.mkdir()
            for module in ('anysolv.py', 'anysolv_versions.py'):
                shutil.copy2(PACKAGE_ROOT / module, installed)
            launcher = [sys.executable, '-B', str(installed / 'anysolv.py')]

            def run(*args, cwd=project, env=None, error=False):
                # Start a new non-interactive Bash process for every command.
                result = subprocess.run(['bash', '-c', 'exec "$@"', 'worker', *launcher, *args],
                                        cwd=cwd, env={**base, **(env or {})}, text=True, capture_output=True)
                if error:
                    self.assertNotEqual(result.returncode, 0)
                    return result.stderr
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads(result.stdout)

            a = run('method', 'default', cwd=PACKAGE_ROOT)
            task = project/'benchmarks'/'jobs'
            (task/'know').mkdir(parents=True)
            (task/'env').mkdir()
            (task/'data').mkdir()
            fixture = PACKAGE_ROOT/'tests/fixtures/weighted-tardiness'
            (task/'task.md').write_text('---\nobjective: {name: weighted_tardiness, direction: minimize}\n---\nJobs\n')
            for src, dest in [('baseline.py','know'), ('evaluate.py','env')]:
                shutil.copyfile(fixture/'benchmark'/src, task/dest/src)
            case = json.loads((fixture/'benchmark/fixtures.json').read_text())['valid'][0]['case']
            (task/'data/dev.jsonl').write_text(json.dumps({'case_id':'case', 'input':case}) + '\n')
            shutil.copyfile(PACKAGE_ROOT/'examples/autoresearch.yaml', project/'settings.yaml')
            init = ['run', 'init', 'trial', '--benchmark', 'jobs', '--config', 'settings.yaml']
            first = run(*init)
            self.assertEqual(first['method']['commit'], a['commit'])
            folder = project/'runs/trial/001'
            seed = 'research/ideas/start.json'
            (folder/seed).write_text(json.dumps({'schema_version':1, 'ideas':[{
                'idea_id':'first', 'hypothesis':'FIFO', 'mechanism':'Order jobs',
                'first_change':'Use input order', 'risks':'Some jobs delayed', 'source_refs':[]}]}))
            run('run','deliver','trial/001','ideas',seed,'--module','ideas')
            worker = run('research','trial/001','--actor','r1','--idea','first')
            guide = Path(worker['researcher_guide'])
            pinned_engine = Path(run('method', 'which', env=worker['environment'])['engine_root'])
            self.assertEqual(guide, pinned_engine/'.agents/skills/anysolvers-run/references/researcher.md')
            self.assertTrue(guide.is_file())
            run('run','activate-session','trial/001','--actor','r1','--native-id','test-native-id')
            draft = Path(run('method','fork',a['ref'],'alternate')['directory'])
            status = draft/'src/anysolvers/run/status.py'
            status.write_text(status.read_text().replace('result = status(args.run)', "result = dict(status(args.run), alternate=True)"))
            registry = draft / 'src/anysolvers/commands.json'
            commands = json.loads(registry.read_text())
            commands['mycheck'] = {'module': 'anysolvers.mycheck', 'help': 'Inspect the selected batch'}
            registry.write_text(json.dumps(commands))
            (registry.parent / 'mycheck.py').write_text(
                'import json, os\ndef main(argv=None, *, prog=None):\n'
                '    print(json.dumps(os.environ["ANYSOLVERS_METHOD_COMMIT"]))\n')
            b = run('method','save','alternate')
            run('method','use',b['ref'])

            second = run(*init,'--new-batch')
            self.assertEqual(second['method']['commit'], b['commit'])
            self.assertTrue(run('status','trial/002')['alternate'])
            self.assertNotIn('alternate', run('status','trial/001'))
            self.assertEqual(run('method','which',env=worker['environment'])['commit'],a['commit'])
            self.assertEqual(run('method','which',cwd=worker['working_directory'])['commit'],a['commit'])
            self.assertEqual(run('session','context',cwd=worker['working_directory'])['session_id'],worker['session_id'])
            self.assertEqual(run('method','which',env={'ANYSOLVERS_METHOD_COMMIT':a['commit']})['commit'],a['commit'])
            self.assertIn('different method',run('status','trial/002',env=worker['environment'],error=True))
            for command in [('research', 'start', 'trial/002'), ('research', 'context', 'trial/002'),
                            ('research', 'checkpoint', 'note.json', '--run', 'trial/002'),
                            ('result', 'select', 'trial/002'), ('result', 'measure', '--run=trial/002'),
                            ('result', 'measure', '--details', 'receipt', 'trial/002')]:
                with self.subTest(command=command):
                    self.assertIn('different method', run(*command, env=worker['environment'], error=True))
            run('method','use',a['ref'])
            self.assertTrue(run('status','trial/002')['alternate'])
            for address in [('trial/002',), ('inspect', '--verbose', 'trial/002'),
                            ('--verbose', '--run', 'trial/002'), ('--verbose', '--run=trial/002')]:
                with self.subTest(address=address):
                    self.assertEqual(run('mycheck', *address), b['commit'])
