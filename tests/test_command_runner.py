"""Command candidates use the same stdin/stdout contract locally and over SSH."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_ssh_execution import local_ssh_environment
from anysolvers.evaluation import runner, ssh


class CommandRunnerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def program(self, argv, assets, executables=()):
        directory = self.root / 'files'
        files = {}
        for name, data in assets.items():
            path = directory / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
            files[name] = dict(sha=hashlib.sha256(data).hexdigest(), executable=name in executables)
        descriptor = dict(schema_version=1, argv=argv, files=files)
        raw = json.dumps(descriptor).encode()
        path = self.root / 'program.json'
        path.write_bytes(raw)
        return dict(descriptor, root=str(directory), descriptor=str(path), sha=hashlib.sha256(raw).hexdigest())

    def measure(self, program, **limits):
        evaluator = SimpleNamespace(score=lambda solution, case: {'score': 1})
        return runner.run_case(program, {'x': 4}, runner.DEFAULT_LIMITS | limits, evaluator, {'kind': 'function'})

    def test_python_reads_helpers_and_private_copy_of_binary_weights(self):
        source = b"""import json, sys
from pathlib import Path
from helper import offset

weights = Path('weights/checkpoint.bin')
value = weights.read_bytes()[0]
weights.write_bytes(b'changed')
print(json.dumps({'solution': json.load(sys.stdin)['x'] + value + offset, 'python': sys.executable}))
"""
        weights = bytes([255]) * 1024 * 1024
        program = self.program(['python3', 'predict.py'],
                               {'predict.py': source, 'helper.py': b'offset = 2', 'weights/checkpoint.bin': weights})
        for _ in range(2):
            result = self.measure(program)
            self.assertTrue(result['valid'], result)
            self.assertEqual(result['solution'], {'solution': 261, 'python': sys.executable})
        self.assertEqual((self.root / 'files/weights/checkpoint.bin').read_bytes(), weights)
        (self.root / 'files/helper.py').write_bytes(b'offset = 3')
        result = self.measure(program)
        self.assertTrue(result['infrastructure_error'])
        self.assertTrue(result['cleanup_confirmed'])
        self.assertIn('Program file changed', result['error'])

    def test_executable_and_literal_argument(self):
        program = self.program(['./bin/cli', 'a b * $HOME'], {'bin/cli': b'#!/bin/sh\nprintf \'"%s"\\n\' "$1"\n'},
                               executables=['bin/cli'])
        result = self.measure(program)
        self.assertTrue(result['valid'], result)
        self.assertEqual(result['solution'], 'a b * $HOME')

    def test_function_and_command_receive_only_runtime_environment_in_their_case_directory(self):
        inspect = """import os
from pathlib import Path

def solve(case):
    return [os.getcwd() == str(Path(__file__).resolve().parent),
            os.getenv("CUDA_VISIBLE_DEVICES"), os.getenv("LC_NUMERIC"),
            os.getenv("ANYSOLVERS_PROJECT_ROOT"), os.getenv("EXAMPLE_AUTH_TOKEN")]
"""
        command = self.program(['python3', 'main.py'], {
            'main.py': (inspect + '\nimport json\nprint(json.dumps(solve({})))').encode()})
        with patch.dict(os.environ, CUDA_VISIBLE_DEVICES='2', LC_NUMERIC='C',
                        ANYSOLVERS_PROJECT_ROOT='/project', EXAMPLE_AUTH_TOKEN='test-only'):
            for entrypoint in (inspect, command):
                result = self.measure(entrypoint)
                self.assertTrue(result['valid'], result)
                self.assertEqual(result['solution'], [True, '2', 'C', None, None])

    def test_invalid_stdout_and_bounded_diagnostics(self):
        program = self.program(['python', 'bad.py'], {
            'bad.py': b'import sys\nprint("diagnostic", file=sys.stderr)\nprint("bad json")'})
        result = self.measure(program)
        self.assertTrue(result['error'].startswith('invalid_output:'), result)
        self.assertEqual(result['diagnostic']['stderr'].strip(), 'diagnostic')
        result = self.measure(program, output_bytes=3)
        self.assertEqual(result['error'], 'output_limit')
        self.assertEqual(sum(map(len, result['diagnostic'].values())), 3)

    def test_episode_reads_one_line_per_turn_and_exits_at_eof(self):
        program = self.program(['python', 'agent.py'], {'agent.py': b"""import json, sys
for count, line in enumerate(sys.stdin, 1):
    print(json.dumps({'action': count, 'seen': json.loads(line)}))
"""})
        def step(state, action):
            self.assertEqual(action, {'action': state + 1, 'seen': {'n': state}})
            state += 1
            return state, {'n': state}, state == 2
        environment = SimpleNamespace(reset=lambda case: (0, {'n': 0}), step=step,
                                      score_episode=lambda state, trace, case: {'score': state})
        result = runner.run_case(program, {'private': 'secret'}, runner.DEFAULT_LIMITS, environment,
                                 {'kind': 'episode', 'max_steps': 3, 'action_wall_s': 1})
        self.assertTrue(result['valid'], result)
        self.assertEqual(result['steps'], 2)
        self.assertEqual(result['score'], 2)

    def test_ssh_upload_and_execute_binary_bundle(self):
        program = self.program(['./run', 'model.bin'], {
            'run': b'#!/bin/sh\nexec python3 -B predict.py "$@"\n',
            'predict.py': b'import json, sys\nprint(json.load(sys.stdin)["x"] + open(sys.argv[1], "rb").read()[0])',
            'model.bin': b'\xff\x00'}, executables=['run'])
        evaluator = self.root / 'evaluate.py'
        evaluator.write_text('def score(solution, case):\n    return {"score": solution}\n')
        cases = self.root / 'cases.jsonl'
        cases.write_text('{"input": {"x": 4}, "case_id": "first"}\n')
        task = SimpleNamespace(root=self.root, protocol={'kind': 'function'},
                               benchmark={'evaluator_file': evaluator.name, 'support_files': []},
                               file_hashes={evaluator.name: hashlib.sha256(evaluator.read_bytes()).hexdigest()})
        deadline = time.monotonic() + 45
        with patch.dict(os.environ, local_ssh_environment(self.root)):
            job = {'id': 'command-case', 'key': 'command-test', 'destination': ssh.target(),
                   'worker': hashlib.sha256(ssh.WORKER.read_bytes()).hexdigest()}
            spec = ssh.prepare(job, task, program, cases, hashlib.sha256(cases.read_bytes()).hexdigest(),
                               'full', runner.DEFAULT_LIMITS, deadline, deadline, 0)
            ssh.call(job, 'submit', job['id'], data=json.dumps(spec).encode())
            with tempfile.TemporaryFile() as records:
                receipt = ssh.collect(job, records, wait_until=deadline)
                self.assertIsNone(receipt['error'], receipt)
                attempt, result = map(json.loads, records.readlines())
        self.assertEqual(attempt['source_sha'], program['sha'])
        self.assertEqual(result['result']['score'], 259)
        self.assertTrue(result['result']['cleanup_confirmed'])
