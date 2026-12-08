"""Atomic files and trace retention can be checked without constructing a batch."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from anysolvers.core import io
from anysolvers.evaluation import retention


class RetentionContracts(unittest.TestCase):
    def test_failed_file_sync_preserves_previous_committed_value(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'state.json'
            io.write_json(path, {'committed':1})
            with patch('anysolvers.core.io.os.fsync', side_effect=OSError('disk sync failed')):
                with self.assertRaises(OSError): io.write_json(path, {'committed':2})
            self.assertEqual(io.read_json(path), {'committed':1})
            self.assertEqual([p.name for p in Path(directory).iterdir()], ['state.json'])

    def test_full_trace_and_failure_window_and_nonmutation(self):
        source = dict(valid=False, score=None, trace=[{'step':i} for i in range(20)],
                      diagnostic={'stdout':'日'*5000}, metrics={'reason':'invalid'})
        before = copy.deepcopy(source)
        summary = retention.retain(source)
        self.assertEqual(source, before)
        self.assertEqual(summary['trace_sample'], source['trace'][-3:])
        self.assertTrue(summary['diagnostic_summary']['stdout']['truncated'])
        self.assertEqual(retention.retain(source, 'full')['trace'], source['trace'])
        self.assertEqual(retention.retain(summary), summary)
        with self.assertRaises(ValueError): retention.retain(source, 'bad')
