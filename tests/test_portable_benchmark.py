"""Published problem packages remain usable outside the project and runs that produced them."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

from test_contracts import PACKAGE_ROOT, write_dataset_files
from anysolvers.benchmark import datasets as package
from anysolvers.benchmark import benchmark
from anysolvers.core import common as c


class PortableBenchmarkTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name).resolve()
        project_patch = patch.object(c, 'ROOT', self.project)
        project_patch.start()
        self.addCleanup(project_patch.stop)
        self.root = self.project / 'benchmarks/scheduling'
        (self.root / 'task').mkdir(parents=True)
        fixture = PACKAGE_ROOT / 'tests/fixtures/weighted-tardiness'
        for name in ('task.json', 'task.md'):
            shutil.copy2(fixture / name, self.root / 'task' / name)
        shutil.copytree(fixture / 'benchmark', self.root / 'datasets/runtime',
                        ignore=shutil.ignore_patterns('__pycache__'))
        example = c.read_json(fixture / 'benchmark/fixtures.json')['valid'][0]['case']
        for purpose, shift in [('anchor', 0), ('final', 4)]:
            write_dataset_files(self.root, {}, example, purpose, purpose, shift,
                                plugin_id='independent-builder')
        self.index = self.root / 'benchmark.yaml'
        index = {'schema_version': 1, 'task': 'task/task.json',
                 'datasets': ['datasets/anchor/manifest.json', 'datasets/final/manifest.json']}
        self.index.write_text(yaml.safe_dump(index, sort_keys=False))

    def check_with_cli(self, project, path):
        command = [sys.executable, str(PACKAGE_ROOT / 'anysolv.py'), 'benchmark', 'check', path]
        env = dict(os.environ, ANYSOLVERS_ENGINE_ROOT=str(PACKAGE_ROOT),
                   ANYSOLVERS_PROJECT_ROOT=str(project))
        output = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True)
        self.assertEqual(output.returncode, 0, output.stderr)
        return json.loads(output.stdout)

    def test_exported_directory_is_a_complete_read_only_benchmark(self):
        local = self.check_with_cli(self.project, 'scheduling')
        with tempfile.TemporaryDirectory() as temporary:
            checkout = Path(temporary).resolve() / 'exported problem'
            shutil.copytree(self.root, checkout)
            files = {p: p.read_bytes() for p in checkout.rglob('*') if p.is_file()}
            copied = self.check_with_cli(checkout, '.')
            self.assertEqual(files, {p: p.read_bytes() for p in checkout.rglob('*') if p.is_file()})
        self.assertEqual(local['datasets'], {'anchor': 'anchor', 'final': 'final'})
        self.assertEqual(local['benchmark']['sha'], copied['benchmark']['sha'])
        self.assertEqual(copied['benchmark']['path'], 'benchmark.yaml')
        self.assertFalse((self.project / 'runs').exists())

    def test_every_declared_input_contributes_to_identity(self):
        def identity():
            return benchmark.reference(*benchmark.load('scheduling'))['sha']

        expected = identity()
        for path in sorted(item for item in self.root.rglob('*') if item.is_file()):
            with self.subTest(path=path.relative_to(self.root)):
                saved = path.read_bytes()
                try:
                    path.write_bytes(saved + b'\n')
                    self.assertNotEqual(expected, identity())
                finally:
                    path.write_bytes(saved)
        self.assertEqual(expected, identity())

    def test_legacy_index_under_symlinked_project_root(self):
        expected = self.check_with_cli(self.project, 'scheduling')
        with tempfile.TemporaryDirectory() as temp:
            alias = Path(temp) / 'project-link'
            alias.symlink_to(self.project, target_is_directory=True)
            relative = self.index.relative_to(self.project)
            result = self.check_with_cli(alias, str(alias / relative))
            self.assertEqual(result, expected)
            self.assertEqual(result['benchmark']['path'], relative.as_posix())

    def test_indexed_batch_can_still_be_created_and_resumed_with_config(self):
        opts = dict(os.environ, ANYSOLVERS_PROJECT_ROOT=str(self.project),
                    ANYSOLVERS_ENGINE_ROOT=str(PACKAGE_ROOT),
                    ANYSOLVERS_METHOD_HOME=str(self.project / 'method-store'))
        command = [sys.executable, '-B', str(PACKAGE_ROOT / 'anysolv.py'), 'run']
        create = ('init', 'indexed', '--benchmark', 'scheduling')
        example = 'examples/autoresearch.yaml'
        rejected = subprocess.run([*command, *create, '--plan', example], cwd=self.project, env=opts,
                                  capture_output=True, text=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn('a compact benchmark', rejected.stderr)
        self.assertFalse((self.project / 'runs/indexed').exists())
        for args in [(*create, '--config', example), ('resume', 'indexed/001')]:
            result = subprocess.run([*command, *args], cwd=self.project, env=opts, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['run_id'], 'indexed/001')
        cfg = c.read_yaml(self.project / 'runs/indexed/001/run.yaml')
        self.assertEqual(cfg['benchmark'], 'benchmarks/scheduling/benchmark.yaml')

    def test_external_generator_provenance_is_preserved(self):
        _, manifest = benchmark.load('scheduling', validate=True)
        record = manifest['deliveries']['dataset']['anchor']
        data = record['manifest']
        self.assertEqual(data['generator']['plugin_id'], 'independent-builder')
        reader = manifest['modules']['datasets']
        self.assertEqual(reader['id'], 'stratified-holdout')
        # A live method still cannot register the same file as its own output.
        cfg = {'modules': manifest['modules'], 'task': manifest['task'],
               'budgets': {'max_cases_per_dataset': None}}
        with self.assertRaisesRegex(ValueError, 'generator module provenance mismatch'):
            package.validate_delivery(self.root, cfg, {'deliveries': {'dataset': {}}},
                                      data, lambda name: self.root / name, reader)

    def test_rejects_run_settings_and_overlapping_final_inputs(self):
        original = self.index.read_text()
        self.index.write_text(original + 'budgets: {researchers: 4}\n')
        with self.assertRaisesRegex(ValueError, 'schema_version 1, task and datasets'):
            benchmark.check('scheduling')
        self.index.write_text(original)
        shutil.copyfile(self.root / 'datasets/anchor/cases.jsonl', self.root / 'datasets/final/cases.jsonl')
        with self.assertRaisesRegex(ValueError, 'final/development input overlap'):
            benchmark.check('scheduling')

    def test_compact_scaffold_preserves_an_existing_indexed_package(self):
        benchmark.create('new-problem')
        original = self.index.read_bytes()
        with self.assertRaisesRegex(ValueError, 'already exists'):
            benchmark.create('scheduling')
        self.assertEqual(self.index.read_bytes(), original)
