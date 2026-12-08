"""Local Git method snapshots never change the input checkout or earlier versions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import anysolv_versions as versions


class MethodVersions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / 'source'
        self.source.mkdir()
        env = patch.dict(os.environ, ANYSOLVERS_METHOD_HOME=str(self.root / 'methods'))
        env.start()
        self.addCleanup(env.stop)
        self.git(self.source, 'init', '-q', '--template=')
        for name, content in {'tools/cli.py': 'print(1)\n', 'tools/schemas.json': '{}',
                              '.agents/skills/anysolvers-run/SKILL.md': 'Initial workflow',
                              '.gitignore': '*.ignored\n__pycache__/\n'}.items():
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        self.git(self.source, 'add', '.')
        self.git(self.source, '-c', 'user.name=Fixture', '-c', 'user.email=test@local',
                 'commit', '-qm', 'original')

    @staticmethod
    def git(path, *args):
        return subprocess.check_output(['git', '-C', path, *args], text=True)

    def command(self, *args):
        with redirect_stdout(StringIO()) as out:
            versions.main(list(args), source=self.source)
        return out.getvalue() if args[0] == 'diff' else json.loads(out.getvalue())

    def test_bootstrap_from_dirty_working_bytes_preserves_project_and_user_index(self):
        cli = self.source / 'tools/cli.py'
        cli.write_text('print("staged")\n')
        self.git(self.source, 'add', 'tools/cli.py')
        cli.write_text('print("working")\n')
        for relative in ('runs/a/001/state.json', 'benchmarks/problem/data/dev.jsonl',
                         'tools/unrelated.ignored', 'private-notes.txt', 'tools/.env', 'tools/a.pem'):
            path = self.source / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('private')
        new_module = self.source / 'modules/new.py'
        new_module.parent.mkdir()
        new_module.write_text('initial = True\n')
        staged = self.git(self.source, 'diff', '--cached')
        status = self.git(self.source, 'status', '--porcelain')
        before = self.git(self.source, 'rev-parse', 'HEAD')
        pin = versions.pin_version(self.source)
        self.assertEqual(versions.default_version(self.root/'missing'), pin)
        installed = versions.resolve_version(pin)
        self.assertEqual(pin['ref'], 'default/v1')
        self.assertEqual((installed / 'tools/cli.py').read_text(), cli.read_text())
        self.assertTrue((installed / 'modules/new.py').is_file())
        self.assertTrue((installed / '.agents/skills/anysolvers-run/SKILL.md').is_file())
        self.assertFalse((installed / 'runs').exists())
        self.assertFalse((installed / 'benchmarks').exists())
        self.assertFalse((installed / 'private-notes.txt').exists())
        self.assertEqual({p.name for p in (installed / 'tools').iterdir()}, {'cli.py', 'schemas.json'})
        self.assertEqual(self.git(self.source, 'diff', '--cached'), staged)
        self.assertEqual(self.git(self.source, 'status', '--porcelain'), status)
        self.assertEqual(self.git(self.source, 'rev-parse', 'HEAD'), before)
        cli.write_text('print("later")\n')
        self.assertEqual(versions.default_version(self.root/'missing-checkout'), pin)
        draft_pin = versions.pin_version(self.source)
        self.assertNotEqual(draft_pin['commit'], pin['commit'])
        self.assertEqual(versions.pin_version(self.source), draft_pin)
        self.assertEqual((installed / 'tools/cli.py').read_text(), 'print("working")\n')

    def test_default_switch_leaves_old_worktree_and_named_snapshots_usable(self):
        original = versions.default_version(self.source)
        draft = Path(self.command('fork', 'default/v1', 'share-findings')['directory'])
        file = draft / '.agents/skills/anysolvers-run/SKILL.md'
        file.write_text('Share findings every round\n')
        self.assertIn('+Share findings every round', self.command('diff', 'default/v1', 'share-findings'))
        pinned = versions.pin_version(draft)
        saved = self.command('save', 'share-findings')
        self.assertEqual(saved, {'ref': 'share-findings/v1', 'commit': pinned['commit']})
        self.assertEqual(self.git(draft, 'status', '--porcelain'), '')
        self.assertEqual(self.command('save', 'share-findings'), saved)
        self.assertEqual(self.command('list')['default'], original)
        self.assertEqual(self.command('use', 'share-findings/v1'), saved)
        file.write_text('Share only negative results\n')
        second = self.command('save', 'share-findings')
        self.assertEqual(second['ref'], 'share-findings/v2')
        self.assertEqual(versions.default_version(self.source), saved)
        self.assertEqual((versions.resolve_version(saved) / file.relative_to(draft)).read_text(),
                         'Share findings every round\n')
        self.assertEqual(self.command('use', 'default/v1'), original)
        with redirect_stdout(StringIO()) as out:
            versions.main(['default', '--commit'], source=self.source)
        self.assertEqual(out.getvalue().strip(), original['commit'])
        with self.assertRaisesRegex(ValueError, 'tag and commit'):
            versions.resolve_version(dict(ref='default/v1', commit=second['commit']))

    def test_new_layout_default_and_historical_batch_use_their_own_entries(self):
        old = versions.default_version(self.source)
        draft = Path(self.command('fork', old['ref'], 'reorganized')['directory'])
        package = draft / 'src/anysolvers'
        (package / 'core').mkdir(parents=True)
        (draft / 'tools/schemas.json').rename(package / 'core/schemas.json')
        (draft / 'tools/cli.py').rename(package / 'cli.py')
        (package / 'cli.py').write_text('print(2)\n')
        (draft / 'examples').mkdir()
        (draft / 'examples/autoresearch.yaml').write_text('schema_version: 9\n')
        current = self.command('save', 'reorganized')
        self.command('use', current['ref'])
        self.assertTrue((versions.resolve_version(current) / 'examples/autoresearch.yaml').is_file())

        batch = self.root / 'project/runs/jobs/001'
        batch.mkdir(parents=True)
        (batch / 'method.json').write_text(json.dumps(old))
        launcher = Path(__file__).resolve().parents[1] / 'anysolv.py'
        env = {k: v for k, v in os.environ.items() if not k.startswith('ANYSOLVERS_')}
        env['ANYSOLVERS_METHOD_HOME'] = str(versions.method_home())
        for cwd, args, expected in [(batch.parents[2], ['status'], '2'),
                                    (batch.parents[2], ['status', 'jobs/001'], '1'),
                                    (batch, ['status'], '1')]:
            result = subprocess.check_output([sys.executable, launcher, *args], cwd=cwd, env=env, text=True)
            self.assertEqual(result.strip(), expected)

    def test_existing_store_and_published_revision_support_read_only_agents(self):
        original = versions.default_version(self.source)
        revision = versions.resolve_version(original)
        home = versions.method_home()
        paths = [*home.rglob('*'), home]
        modes = {p: p.stat().st_mode & 0o777 for p in paths}
        try:
            for p in paths:
                p.chmod(modes[p] & ~0o222)
            before = {p: p.stat().st_mtime_ns for p in paths}
            for _ in range(2):
                self.assertEqual(versions.default_version(self.source), original)
                self.assertEqual(versions.resolve_version(original), revision)
                self.assertEqual(versions.pin_version(revision), original)
                self.assertEqual(self.command('default')['directory'], str(revision))
                self.assertEqual(self.command('list')['default'], original)
            self.assertEqual(before, {p: p.stat().st_mtime_ns for p in [*home.rglob('*'), home]})
        finally:
            for p in sorted(paths, key=lambda path: len(path.parts)):
                p.chmod(modes[p])

    def test_concurrent_materialization_uses_one_complete_revision(self):
        def bootstrap(_):
            pin = versions.default_version(self.source)
            return pin['commit'], versions.resolve_version(pin)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(bootstrap, range(4)))
        self.assertEqual(len(set(results)), 1)
        sha, directory = results[0]
        (directory / 'tools/cli.py').write_text('modified')
        with self.assertRaisesRegex(ValueError, 'immutable method checkout'):
            versions.resolve_version({'commit': sha})
