"""An installed launcher reads commands and code from the explicitly selected checkout."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


CHECKOUT = Path(__file__).resolve().parents[1]


class LauncherTests(unittest.TestCase):
    def test_first_help_and_researcher_interpreter_from_standalone_launcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            launcher = root / 'installed' / 'anysolv.py'
            launcher.parent.mkdir()
            shutil.copy2(CHECKOUT / 'anysolv.py', launcher)
            shutil.copy2(CHECKOUT / 'anysolv_versions.py', launcher.parent)
            project = root / 'project'
            project.mkdir()
            env = {k: v for k, v in os.environ.items() if not k.startswith('ANYSOLVERS_')}
            env['ANYSOLVERS_METHOD_HOME'] = str(root / 'methods')

            def help_text():
                result = subprocess.run([sys.executable, '-B', str(launcher), '--help'],
                                        cwd=project, env=env, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout.strip()

            self.assertIn('anysolv method default', help_text())
            self.assertFalse((root / 'methods').exists())
            # A worker's engine root has code only. Its dependency environment
            # is next to the original launcher that the system Python invoked.
            engine = root / 'engine'
            package = engine / 'src/anysolvers'
            (package / 'core').mkdir(parents=True)
            (package / 'core/schemas.json').write_text('{}')
            (package / 'cli.py').write_text('import sys\nprint(sys.executable)\n')
            python = launcher.parent / '.venv/bin/python'
            python.parent.mkdir(parents=True)
            python.symlink_to(sys.executable)
            env['ANYSOLVERS_ENGINE_ROOT'] = str(engine)
            self.assertEqual(help_text(), str(python))

    def test_extend_checkout_without_reinstalling_launcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            engine = root / 'engine'
            project = root / 'data project'
            shutil.copytree(CHECKOUT / 'src', engine / 'src', ignore=shutil.ignore_patterns('__pycache__'))
            project_registry = project / 'src/anysolvers/commands.json'
            project_registry.parent.mkdir(parents=True)
            project_registry.write_text(json.dumps({
                'data-only': {'module': 'ignore_me', 'help': 'unrelated project data'}}))
            (project / 'value.txt').write_text('independent workspace')

            installed = Path(sys.executable).parent / 'anysolv'
            if installed.is_file():
                launcher = [str(installed)]
            else:
                # Minimal source installations can deploy the same standalone launcher.
                portable = root / 'installed' / 'anysolv.py'
                portable.parent.mkdir()
                shutil.copy2(CHECKOUT / 'anysolv.py', portable)
                shutil.copy2(CHECKOUT / 'anysolv_versions.py', portable.parent)
                launcher = [sys.executable, str(portable)]

            def execute(*args):
                proc = subprocess.run([*launcher, *args], cwd=project, text=True, capture_output=True,
                    env={**os.environ, 'ANYSOLVERS_ENGINE_ROOT':str(engine),
                         'ANYSOLVERS_PROJECT_ROOT':str(project)}, timeout=10)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                return proc.stdout

            self.assertNotIn('sample-output', execute('--help'))
            local = engine / 'src/anysolvers/sample_output.py'
            local.write_text("""import argparse
import json
import os
from pathlib import Path


def main(argv=None, *, prog=None):
    parser = argparse.ArgumentParser(prog=prog)
    parser.add_argument('--label', required=True)
    args = parser.parse_args(argv)
    value = (Path(os.environ['ANYSOLVERS_PROJECT_ROOT']) / 'value.txt').read_text()
    print(json.dumps([args.label, value, str(Path(__file__).resolve())]))
""")
            registry = engine / 'src/anysolvers/commands.json'
            entries = json.loads(registry.read_text())
            entries['sample-output'] = {'module': 'anysolvers.sample_output', 'help': 'Read a sample value'}
            registry.write_text(json.dumps(entries))

            help_text = execute('--help')
            self.assertIn('sample-output', help_text)
            self.assertNotIn('data-only', help_text)
            self.assertIn('usage: anysolv sample-output ', execute('sample-output', '--help'))
            self.assertEqual(json.loads(execute('sample-output', '--label', 'two words')),
                             ['two words', 'independent workspace', str(local.resolve())])
