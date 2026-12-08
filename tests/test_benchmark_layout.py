"""The authoring CLI checks the package without importing the code inside it."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from checkout import PACKAGE_ROOT as ENGINE
from anysolvers.benchmark import layout
from anysolvers.core import common as c


class BenchmarkLayoutTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name).resolve()
        setting = patch.object(c, 'ROOT', self.project)
        setting.start()
        self.addCleanup(setting.stop)
        self.root = self.project / 'benchmarks/example'

    def write_package(self):
        layout.create('example')
        (self.root / 'task.md').write_text('# Find the smallest value\n')
        (self.root / 'data/dev.jsonl').write_text('{"case_id":"a","input":{"seed":7}}\n')
        for name in ('know/baseline.py', 'env/evaluate.py'):
            (self.root / name).write_text('raise RuntimeError("benchmark check imported this file")\n')

    def cli(self, *args, cwd=None, detached=False, succeeds=True):
        env = dict(os.environ, ANYSOLVERS_ENGINE_ROOT=str(ENGINE))
        if detached:
            env.pop('ANYSOLVERS_PROJECT_ROOT', None)
        else:
            env['ANYSOLVERS_PROJECT_ROOT'] = str(self.project)
        result = subprocess.run([sys.executable, '-B', str(ENGINE / 'anysolv.py'), 'benchmark', *args],
                                env=env, cwd=cwd or self.project, capture_output=True, text=True, timeout=10)
        if succeeds:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0)
        return result.stderr

    def test_init_creates_empty_folders_and_check_lists_all_missing_files(self):
        result = self.cli('init', 'example')
        self.assertEqual(result['required'], list(layout.REQUIRED))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ['data', 'env', 'know'])
        (self.root / 'task.md').write_text('  \n')
        errors = self.cli('check', 'example', succeeds=False)
        for name in layout.REQUIRED:
            self.assertIn(name, errors)
        self.assertIn('empty', errors)
        self.assertIn('already exists', self.cli('init', 'example', succeeds=False))
        self.assertEqual((self.root / 'task.md').read_text(), '  \n')

    def test_canonical_package_and_detached_copy_have_the_same_identity(self):
        self.write_package()
        (self.root / 'env/env.py').write_text('raise RuntimeError("run only during evaluation")\n')
        (self.root / 'data/final.jsonl').write_text('{"case_id":"b","input":{"seed":11}}\n')
        (self.root / 'data/large.jsonl').write_text('{"case_id":"c","input":{"seed":13}}\n')
        (self.root / 'know' / 'papers').mkdir()
        (self.root / 'know/papers/method.txt').write_text('A reference document.')
        public = self.cli('check', 'example')
        self.assertEqual(public['datasets'], {'dev':'anchor', 'final':'final', 'large':'challenge'})
        self.assertEqual(public['benchmark']['path'], 'benchmarks/example')
        with tempfile.TemporaryDirectory() as temp:
            copied = Path(temp).resolve() / 'a portable problem'
            shutil.copytree(self.root, copied)
            before = layout.files(copied)
            for ref in ('.', str(copied)):
                self.assertEqual(self.cli('check', ref, cwd=copied, detached=True)['benchmark']['sha'],
                                 public['benchmark']['sha'])
            self.assertEqual(before, layout.files(copied))

    def test_symlinked_project_root_preserves_compact_reference_and_checks_its_suffix(self):
        self.write_package()
        with tempfile.TemporaryDirectory() as temp:
            alias = Path(temp) / 'project-link'
            alias.symlink_to(self.project, target_is_directory=True)
            reference = alias / 'benchmarks/example'
            expected = self.cli('check', 'example')['benchmark']
            self.assertEqual(self.cli('check', str(reference))['benchmark'], expected)

            back = self.project / 'back'
            back.symlink_to(self.project, target_is_directory=True)
            self.assertIn('symlink', self.cli('check', str(alias/'back/benchmarks/example'), succeeds=False))
            exported = Path(temp) / 'exported'
            shutil.copytree(self.root, exported/'example')
            (self.project/'outside').symlink_to(exported, target_is_directory=True)
            self.assertIn('symlink', self.cli('check', str(alias/'outside/example'), succeeds=False))
            self.assertIn('contained relative path',
                          self.cli('check', str(alias/'benchmarks/../benchmarks/example'), succeeds=False))

    def test_deep_check_runs_rules_and_checks_splits_without_creating_a_batch(self):
        self.write_package()
        self.assertIn('frontmatter', self.cli('check', 'example', '--validate', succeeds=False))
        (self.root/'task.md').write_text('---\ntask_id: example\nobjective: {direction: maximize}\n---\nDemo')
        scorer = self.root/'env/evaluate.py'
        scorer.write_text('def validate_input(case):\n    assert "seed" in case\n'
                          'def score(value, case):\n    return {"score": value, "metrics": {}}\n')
        self.assertEqual(self.cli('check', 'example', '--validate')['task_id'], 'example')
        with tempfile.TemporaryDirectory() as tmp:
            detached = Path(tmp).resolve()/'External Package'
            shutil.copytree(self.root, detached)
            self.assertEqual(self.cli('check', str(detached), '--validate')['task_id'], 'example')
        (self.root/'env/fixtures.json').write_text('{}')
        self.assertIn('required', self.cli('check', 'example', '--validate', succeeds=False))
        (self.root/'env/fixtures.json').unlink()
        shutil.copyfile(self.root/'data/dev.jsonl', self.root/'data/final.jsonl')
        self.assertTrue(self.cli('check', 'example')['ok'])
        self.assertIn('overlap', self.cli('check', 'example', '--validate', succeeds=False))
        self.assertFalse((self.project/'runs').exists())

    def test_hashes_include_helpers_and_references_and_ignore_interpreter_caches(self):
        self.write_package()
        sha = layout.check(self.root)['benchmark']['sha']
        cache = self.root / 'env/__pycache__'
        cache.mkdir()
        (cache / 'evaluate.pyc').write_bytes(b'ignored')
        self.assertEqual(layout.check(self.root)['benchmark']['sha'], sha)
        for name in ('env/env.py', 'know/notes.txt', 'data/extra.bin'):
            with self.subTest(name=name):
                path = self.root / name
                path.write_bytes(b'package asset')
                self.assertIn(name, layout.files(self.root))
                self.assertNotEqual(layout.check(self.root)['benchmark']['sha'], sha)
                path.unlink()

    def test_empty_scaffold_recovers_and_symlinks_are_rejected(self):
        with patch.object(Path, 'rename', side_effect=OSError('full disk')):
            with self.assertRaises(OSError):
                layout.create('example')
        self.assertEqual(list(self.root.parent.iterdir()), [])
        self.write_package()
        (self.root / 'know/directory-link').symlink_to(self.project, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            layout.files(self.root)
        (self.root / 'know/directory-link').unlink()
        (self.root / 'env/evaluate.py').unlink()
        (self.root / 'env/evaluate.py').symlink_to(self.root / 'know/baseline.py')
        with self.assertRaisesRegex(ValueError, 'symlink'):
            layout.files(self.root)
