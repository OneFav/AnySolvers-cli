"""Exercise the researcher's CLI, real subprocess scoring and frozen final replay."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import test_collaboration as fixture
from test_contracts import PACKAGE_ROOT, checkpoint_session
from anysolvers.evaluation import measure
from anysolvers.core import common


class EvaTests(unittest.TestCase):
    setUpBase = fixture.CollaborationTests.setUpBase
    command = fixture.CollaborationTests.command
    snapshot = fixture.CollaborationTests.snapshot
    setUp = fixture.CollaborationTests.setUp

    def eva(self, *arguments, bind_session=True, check=True):
        env = os.environ.copy()
        env.update(self.session['environment'])
        if not bind_session:
            for key in ('ANYSOLVERS_RUN', 'ANYSOLVERS_SESSION', 'ANYSOLVERS_PROJECT_ROOT'):
                env.pop(key, None)
        # Source-only checkouts exercise the same entry function as installed launchers.
        env['PYTHONPATH'] = str(PACKAGE_ROOT)
        installed = Path(sys.executable).parent / 'anysolv'
        launcher = ([str(installed), 'eva'] if installed.is_file() else
                    [sys.executable, '-B', '-m', 'anysolv', 'eva'])
        result = subprocess.run([*launcher, *arguments], env=env, cwd=self.session['working_directory'],
                                text=True, capture_output=True, timeout=40)
        if not check:
            return result
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def test_python_shorthand_scores_helpers_and_weights_then_replays_frozen_files(self):
        directory, _, state = self.snapshot()
        self.assertNotIn('working_directory', state['sessions'][0])
        draft = Path(self.session['working_directory'])
        (draft / 'models').mkdir()
        weights = draft / 'models' / 'model.bin'
        weights.write_bytes(b'forward' + bytes(70000))
        (draft / 'policy.py').write_text(
            'from pathlib import Path\n'
            'def order(case):\n'
            '    weights = Path("models/model.bin").read_bytes()\n'
            '    assert len(weights) == 70007 and weights.startswith(b"forward")\n'
            '    return [job["id"] for job in case["jobs"]]\n')
        (draft / 'ranking.py').write_text(
            'import json, sys\nfrom policy import order\n'
            'print(json.dumps({"order": order(json.load(sys.stdin))}))\n')

        first = self.eva('ranking.py', bind_session=False)
        self.assertEqual(first['dataset_id'], 'anchor-a')
        self.assertEqual(first['valid_cases'], 1, first)
        self.assertEqual(first['score'], 34)
        self.assertEqual(self.eva('ranking.py'), first)
        summary = common.read_json(directory / first['summary_file'])
        self.assertTrue((directory / summary['details_file']).is_file())

        (draft / 'policy.py').unlink()
        weights.write_bytes(b'different after development')
        checkpoint_session(self, 'r1')
        self.command('end-session', actor='r1', status='completed')
        selection = self.command('select', candidate=first['candidate_id'])
        final = measure.evaluate(self.run_id, selection['candidate_id'], 'final-a', 'frozen-final')
        self.assertTrue(final['all_valid'], final)
        self.assertEqual(final['source_sha'], summary['source_sha'])

    def test_shell_command_preserves_arguments_and_can_resume_by_id(self):
        draft = Path(self.session['working_directory'])
        (draft / 'order.sh').write_text(
            'test "$1" = "with spaces" || exit 2\n'
            'cat > /dev/null\n'
            "echo '{\"order\":[\"A\",\"B\",\"C\",\"D\",\"E\",\"F\"]}'\n")
        argv = ['--id', 'try-shell', 'sh', 'order.sh', 'with spaces']
        first = self.eva(*argv)
        self.assertEqual(first['valid_cases'], 1, first)
        (draft / 'order.sh').write_text('exit 5\n')
        self.assertEqual(self.eva(*argv), first)
        refused = self.eva('--dataset', 'final-a', 'sh', 'order.sh', check=False)
        self.assertNotEqual(refused.returncode, 0, refused.stdout)
        self.assertEqual(len(self.snapshot()[2]['evaluations']), 1)
        changed = self.eva('sh', 'order.sh', 'with spaces')
        self.assertNotEqual(changed['candidate_id'], first['candidate_id'])
        self.assertEqual(changed['valid_cases'], 0, changed)
