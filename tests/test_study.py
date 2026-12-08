"""Study initialization checks in disposable roots; no candidates."""
import copy
import fcntl
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import yaml

from checkout import PACKAGE_ROOT, copy_legacy_engine
from anysolvers.legacy import study
from anysolvers.core import common
from test_contracts import custom_method, write_dataset_files


class StudyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='anysolvers-study-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        engine_patch = patch.object(common, 'ENGINE_ROOT', self.root)
        engine_patch.start()
        self.addCleanup(engine_patch.stop)
        copy_legacy_engine(self.root)
        shutil.copytree(PACKAGE_ROOT / 'tests/fixtures', self.root / 'tests/fixtures')
        import yaml
        config_file = self.root / 'configs/smoke.yaml'
        config = yaml.safe_load(config_file.read_text())
        config['task'] = 'tests/fixtures/weighted-tardiness/task.json'
        config_file.write_text(yaml.safe_dump(config))
        replacement = patch.object(common, 'ROOT', self.root)
        replacement.start()
        self.addCleanup(replacement.stop)
        self.case = common.read_json(self.root / 'tests/fixtures/weighted-tardiness/benchmark/fixtures.json')['valid'][0]['case']
        study.create('shared-study', 'configs/smoke.yaml')
        self.initialization = self.root / 'runs/shared-study/initialization'

    def dataset(self, key='anchor-a', purpose='anchor', shift=0):
        cfg = common.read_json(self.initialization / 'manifest.json')
        relative, _ = write_dataset_files(self.initialization, cfg, self.case, key, purpose, shift)
        return relative

    def ideas(self):
        relative = 'ideas/first-ideas.json'
        common.write_json(self.initialization / relative, {'schema_version': 1, 'ideas': [{
            'idea_id': 'first', 'hypothesis': 'A hypothesis', 'mechanism': 'A mechanism',
            'first_change': 'A change', 'risks': 'A risk', 'source_refs': []}]})
        return relative

    def populated(self):
        study.deliver('shared-study', 'dataset', self.dataset())
        study.deliver('shared-study', 'ideas', self.ideas())

    def test_create_copies_only_definition_files_without_study_run_config(self):
        root, manifest = study.load('shared-study')
        self.assertEqual(root, self.initialization)
        self.assertEqual(set(manifest['modules']), {'task', 'datasets', 'ideas'})
        self.assertEqual({p.name for p in (root / 'task').iterdir()}, {'task.json', 'task.md'})
        self.assertFalse((root.parent / 'run.yaml').exists())
        self.assertEqual(list((root / 'datasets').iterdir()), [])
        shutil.rmtree(self.root / 'tests/fixtures')
        (self.root / 'configs/smoke.yaml').unlink()
        self.assertTrue(study.check('shared-study')['ok'])

    def test_seal_and_shared_records_preserve_registry(self):
        self.populated()
        study.seal('shared-study')
        _, manifest = study.load('shared-study', require_sealed=True)
        shared = study.shared_records(manifest)
        self.assertEqual(shared['dataset']['anchor-a']['scope'], 'initialization')
        self.assertNotIn('scope', manifest['deliveries']['dataset']['anchor-a'])
        shared['dataset'].clear()
        self.assertEqual(len(manifest['deliveries']['dataset']), 1)
        summary = study.check('shared-study')
        self.assertEqual(summary['deliveries'], {'dataset': 1, 'ideas': 1})
        self.assertNotIn('manifest', json.dumps(summary))
        before = (self.initialization / 'manifest.json').read_bytes()
        with self.assertRaisesRegex(ValueError, 'immutable'):
            study.deliver('shared-study', 'ideas', self.ideas())
        with self.assertRaisesRegex(ValueError, 'immutable'):
            study.seal('shared-study')
        self.assertEqual((self.initialization / 'manifest.json').read_bytes(), before)

    def test_in_place_task_registration_without_copy_or_overwrite(self):
        import yaml
        destination = self.root / 'runs/in-place/initialization/task'
        shutil.copytree(self.initialization / 'task', destination)
        before = {p.name: (p.stat().st_ino, p.read_bytes()) for p in destination.iterdir()}
        config = common.read_yaml(self.root / 'configs/smoke.yaml')
        config['task'] = 'runs/in-place/initialization/task/task.json'
        (self.root / 'configs/in-place.yaml').write_text(yaml.safe_dump(config))
        study.create('in-place', 'configs/in-place.yaml')
        self.assertTrue(study.check('in-place')['ok'])
        self.assertEqual(before, {p.name: (p.stat().st_ino, p.read_bytes()) for p in destination.iterdir()})
        with self.assertRaisesRegex(ValueError, 'exists'):
            study.create('in-place', 'configs/in-place.yaml')

    def test_invalid_in_place_registration_keeps_user_files(self):
        import yaml
        destination = self.root / 'runs/in-place/initialization/task'
        shutil.copytree(self.initialization / 'task', destination)
        (destination / 'notes.txt').write_text('preserve this file')
        config = common.read_yaml(self.root / 'configs/smoke.yaml')
        config['task'] = 'runs/in-place/initialization/task/task.json'
        (self.root / 'configs/in-place.yaml').write_text(yaml.safe_dump(config))
        with self.assertRaisesRegex(ValueError, 'two referenced'):
            study.create('in-place', 'configs/in-place.yaml')
        self.assertEqual((destination / 'notes.txt').read_text(), 'preserve this file')
        self.assertFalse((destination.parent / 'manifest.json').exists())

    def test_sealed_generators_are_provenance_but_contracts_remain_pinned(self):
        self.populated()
        study.seal('shared-study')
        for relative in ('src/anysolvers/benchmark/datasets.py', 'src/anysolvers/benchmark/task.py'):
            path = self.root / relative
            path.write_text(path.read_text() + "\nraise RuntimeError('old generator must not execute')\n")
        self.assertTrue(study.check('shared-study')['ok'])
        study.load('shared-study', require_sealed=True)
        schema = self.root / 'src/anysolvers/benchmark/schemas/dataset.json'
        schema.write_text(schema.read_text() + '\n')
        with self.assertRaisesRegex(ValueError, 'changed'):
            study.load('shared-study', require_sealed=True)

    def test_resume_legacy_draft_rechecks_registered_inputs_before_rebinding(self):
        from anysolvers.legacy.study import resume
        from anysolvers.core.module_runtime import read_module

        # Create the draft through its old Markdown-descriptor interface.
        current = common.read_json(self.initialization / 'manifest.json')['modules']
        config = common.read_yaml(self.root / 'configs/smoke.yaml')
        config['modules'] = {}
        descriptors = {}
        for slot in current:
            descriptor = custom_method(self.root, slot, 'legacy-' + slot)
            config['modules'][slot] = {'use': str(descriptor.parent.relative_to(self.root))}
            if slot == 'ideas':
                # The replacement is a standalone schema with its package name as ID.
                meta = common.read_yaml(descriptor)
                meta.update(id=descriptor.parent.name, version='2.0.0',
                            accepts=['run_config', 'task', 'authorized_inputs', 'dataset', 'candidate', 'evaluation'])
                descriptor.write_text(yaml.safe_dump(meta))
                descriptors[descriptor] = None
            else:
                original = descriptor.read_bytes()
                descriptor.with_name('MODULE.md').write_bytes(b'---\n' + original + b'---\nOld agent instructions.\n')
                descriptor.unlink()
                descriptors[descriptor] = original
        (self.root / 'configs/legacy.yaml').write_text(yaml.safe_dump(config))
        study.create('legacy-draft', 'configs/legacy.yaml')
        self.initialization = self.root / 'runs/legacy-draft/initialization'
        study.deliver('legacy-draft', 'dataset', self.dataset())
        for yaml_path, original in descriptors.items():
            if original is None:
                yaml_path.unlink()
                continue
            yaml_path.write_bytes(original)
            yaml_path.with_name('MODULE.md').unlink()

        path = self.initialization / 'manifest.json'
        before = path.read_bytes()
        old = common.parse_json(before)['deliveries']['dataset']['anchor-a']
        with self.assertRaisesRegex(ValueError, 'study resume legacy-draft'):
            study.check('legacy-draft')
        generator = self.root / config['modules']['datasets']['use'] / 'datasets.py'
        contents = generator.read_bytes()
        generator.write_bytes(contents + b'\n')
        with self.assertRaisesRegex(ValueError, 'differs beyond'):
            resume('legacy-draft')
        self.assertEqual(path.read_bytes(), before)
        generator.write_bytes(contents)
        cases = self.initialization / 'datasets/anchor-a/cases.jsonl'
        data = cases.read_bytes()
        cases.write_bytes(data + b'\n')
        with self.assertRaisesRegex(ValueError, 'delivery changed'):
            resume('legacy-draft')
        self.assertEqual(path.read_bytes(), before)
        cases.write_bytes(data)
        state = self.initialization.parent / '001/state.json'
        common.write_json(state, {})
        with self.assertRaisesRegex(ValueError, 'existing batch'):
            resume('legacy-draft')
        self.assertEqual(path.read_bytes(), before)
        state.unlink()

        self.assertEqual(set(resume('legacy-draft')['updated_descriptors']), set(current))
        revised = common.read_json(path)['deliveries']['dataset']['anchor-a']
        expected = read_module(config['modules']['datasets']['use'])['sha']
        self.assertEqual(revised, dict(old, module_sha=expected))
        self.assertEqual(resume('legacy-draft')['updated_descriptors'], [])
        study.deliver('legacy-draft', 'ideas', self.ideas())
        study.seal('legacy-draft')
        sealed = path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'immutable'):
            resume('legacy-draft')
        self.assertEqual(path.read_bytes(), sealed)

    def test_resume_updates_packaged_readers_after_framework_directory_move(self):
        self.populated()
        path = self.initialization / 'manifest.json'
        current = common.read_json(path)
        historical = copy.deepcopy(current)
        for slot, name, old_sha in (
                ('datasets', study.DATASET_VALIDATOR, 'c9a5e26661b48acd9959d7898bf8388477249a7dbd1cdc8089454bafecfd4555'),
                ('task', study.TASK_READER, '5d213ecc58bd86636e408259904035f704a5801817bde05a96cd74caea0ef98b')):
            historical['modules'][slot]['resources'][name]['sha'] = old_sha
        common.write_json(path, historical)
        self.assertEqual(set(study.resume('shared-study')['updated_descriptors']), {'task', 'datasets'})
        self.assertEqual(common.read_json(path), current)

    def test_resume_updates_registry_from_614b932_and_checks_other_inputs(self):
        self.populated()
        path = self.initialization / 'manifest.json'
        current = common.read_json(path)
        historical = copy.deepcopy(current)
        registry = 'src/anysolvers/core/builtins.py'
        for module in historical['modules'].values():
            module['resources'][registry]['sha'] = 'd5b5c16c8319b5df183892c83a847e5a0868704638ccfa8343e5f8c86900b136'
        common.write_json(path, historical)
        before = path.read_bytes()
        cases = self.initialization / 'datasets/anchor-a/cases.jsonl'
        original = cases.read_bytes()
        cases.write_bytes(original + b'\n')
        with self.assertRaisesRegex(ValueError, 'delivery changed'):
            study.resume('shared-study')
        self.assertEqual(path.read_bytes(), before)
        cases.write_bytes(original)
        self.assertEqual(set(study.resume('shared-study')['updated_descriptors']), set(current['modules']))
        self.assertEqual(common.read_json(path), current)

    def test_resume_relocates_the_previous_checkout_dataset_binding(self):
        self.populated()
        path = self.initialization / 'manifest.json'
        current = common.read_json(path)
        historical = copy.deepcopy(current)
        # This is the recorded binding from checkout ea2705a1, including its actual file hashes.
        old = common.read_json(PACKAGE_ROOT / 'tests/fixtures/legacy-dataset-method.json')
        historical['modules']['datasets'] = old
        for record in historical['deliveries']['dataset'].values():
            record['module_sha'] = old['sha']
        self.assertFalse((self.root / old['path']).exists())

        damaged = copy.deepcopy(historical)
        key = 'modules/datasets/stratified_holdout/schemas/dataset.json'
        damaged['modules']['datasets']['resources'][key]['sha'] = '0' * 64
        common.write_json(path, damaged)
        with self.assertRaisesRegex(ValueError, 'differs beyond'):
            study.resume('shared-study')
        self.assertEqual(common.read_json(path), damaged)

        common.write_json(path, historical)
        self.assertEqual(study.resume('shared-study')['updated_descriptors'], ['datasets'])
        self.assertEqual(common.read_json(path), current)

    def test_resume_precompact_draft_updates_only_known_reader_after_replay(self):
        self.populated()
        path = self.initialization / 'manifest.json'
        original = common.read_json(path)
        previous = copy.deepcopy(original)
        validator = previous['modules']['datasets']['resources'][study.DATASET_VALIDATOR]
        validator['sha'] = '415c695b1cb38ea6866ed74decf3ee7d18304d71bc85980d960aaf09d974469b'
        common.write_json(path, previous)
        before = path.read_bytes()
        # An additional edit to the current reader must still be rejected.
        descriptor = self.root / previous['modules']['datasets']['path']
        content = descriptor.read_bytes()
        descriptor.write_bytes(content + b'\n')
        with self.assertRaisesRegex(ValueError, 'differs beyond'):
            study.resume('shared-study')
        self.assertEqual(path.read_bytes(), before)
        descriptor.write_bytes(content)
        with patch.object(study, '_replay_deliveries', wraps=study._replay_deliveries) as replay:
            self.assertEqual(study.resume('shared-study')['updated_descriptors'], ['datasets'])
            replay.assert_called_once()
        self.assertEqual(common.read_json(path), original)
        self.assertEqual(study.resume('shared-study')['updated_descriptors'], [])

    def test_seal_requires_anchor_and_ideas(self):
        with self.assertRaisesRegex(ValueError, 'anchor'):
            study.seal('shared-study')
        study.deliver('shared-study', 'dataset', self.dataset())
        with self.assertRaisesRegex(ValueError, 'ideas'):
            study.seal('shared-study')
        with self.assertRaisesRegex(ValueError, 'sealed'):
            study.load('shared-study', require_sealed=True)

    def test_failed_delivery_leaves_registry_unchanged(self):
        study.deliver('shared-study', 'dataset', self.dataset())
        before = (self.initialization / 'manifest.json').read_bytes()
        with self.assertRaisesRegex(ValueError, 'anchor'):
            study.deliver('shared-study', 'dataset', self.dataset('anchor-b', shift=1))
        with self.assertRaisesRegex(ValueError, 'overlap'):
            study.deliver('shared-study', 'dataset', self.dataset('final-a', 'final'))
        self.assertEqual((self.initialization / 'manifest.json').read_bytes(), before)
        study.deliver('shared-study', 'dataset', self.dataset('final-b', 'final', 2))

    def test_tampered_registered_delivery_and_task_rejected(self):
        self.populated()
        study.seal('shared-study')
        cases = self.initialization / 'datasets/anchor-a/cases.jsonl'
        original = cases.read_bytes()
        cases.write_text('changed')
        with self.assertRaisesRegex(ValueError, 'changed'):
            study.load('shared-study')
        cases.write_bytes(original)
        _, manifest = study.load('shared-study')
        task = self.root / manifest['task']['files']['description_file']['path']
        task.write_text('changed')
        with self.assertRaisesRegex(ValueError, 'changed'):
            study.check('shared-study')

    def test_symlinks_and_cross_namespace_paths_rejected(self):
        outside = self.root / 'outside.json'
        common.write_json(outside, {'schema_version': 1, 'ideas': []})
        (self.initialization / 'ideas/link.json').symlink_to(outside)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            study.deliver('shared-study', 'ideas', 'ideas/link.json')
        for relative in ('../outside.json', str(outside), 'task/task.json'):
            with self.subTest(relative=relative), self.assertRaises(ValueError):
                study.deliver('shared-study', 'ideas', relative)

    def test_task_symlink_or_invalid_source_does_not_leave_partial_study(self):
        task = self.root / 'tests/fixtures/weighted-tardiness/task.md'
        task.unlink()
        task.symlink_to(self.root / 'tests/fixtures/weighted-tardiness/benchmark/baseline.py')
        with self.assertRaisesRegex(ValueError, 'symlink'):
            study.create('bad-study', 'configs/smoke.yaml')
        self.assertFalse((self.root / 'runs/bad-study').exists())

    def test_directory_lock_and_legacy_path_rejection(self):
        descriptor = os.open(self.initialization.parent, os.O_RDONLY)
        self.addCleanup(os.close, descriptor)
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with self.assertRaisesRegex(ValueError, 'another study'):
            study.check('shared-study')
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        legacy = self.root / 'runs/legacy'
        legacy.mkdir()
        (legacy / 'run.yaml').write_text('schema_version: 4\n')
        with self.assertRaisesRegex(ValueError, 'legacy'):
            study.load('legacy')
        with self.assertRaisesRegex(ValueError, 'exists'):
            study.create('legacy', 'configs/smoke.yaml')
        self.assertEqual(list(legacy.iterdir()), [legacy / 'run.yaml'])


if __name__ == '__main__':
    unittest.main()
