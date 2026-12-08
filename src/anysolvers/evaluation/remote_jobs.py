"""Submit an immutable SSH job and recover its journal using the original job ID."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

from anysolvers.core import common
from anysolvers.evaluation import receipts, ssh


class RemoteReceiptPending(RuntimeError):
    """The original remote job may still be running. Only fetch it on recovery."""


def _collect(summary, journal, cases, wait_until=None, prefix_scores=()):
    job = summary['remote_job']
    # Validate the entire returned journal before replacing the local copy.
    with tempfile.TemporaryFile() as received, tempfile.NamedTemporaryFile(dir=journal.parent, delete=False) as output:
        staging = Path(output.name)
        try:
            receipt = ssh.collect(job, received, wait_until=wait_until)
            scores = list(prefix_scores)
            final = dict(summary, status='running', completed_cases=0, valid_cases=0, cleanup_confirmed=True,
                         wall_s=0., queue_wait_s=0., infrastructure_error=False)
            if summary.get('prefix'):
                for key in ('completed_cases', 'valid_cases', 'wall_s', 'queue_wait_s'):
                    final[key] = summary[key]
            for index, line in enumerate(received, start=final['completed_cases']):
                result_line = received.readline()
                if receipt['error'] == 'worker_interrupted' and not result_line.endswith(b'\n'):
                    break
                attempt = common.parse_json(line)
                if index >= len(cases) or not result_line:
                    raise ValueError('unexpected SSH case count or incomplete case')
                result = common.parse_json(result_line)
                row = cases[index]
                if (attempt['type'] != 'attempt' or result['type'] != 'result'
                        or attempt['case_id'] != row['case_id'] or result['case_id'] != row['case_id']
                        or attempt['source_sha'] != summary['source_sha']
                        or attempt['input_sha'] != common.digest(row['input'])):
                    raise ValueError('SSH record differs from submitted case')
                receipts.record_score(final, scores, result['result'])
                output.write(line)
                output.write(result_line)
            if receipt['error']:
                final.update(status='failed', error=receipt['error'], infrastructure_error=receipt['infrastructure_error'])
            elif final['completed_cases'] != len(cases):
                raise ValueError('incomplete SSH results')
            receipts.finish(final, scores)
            final['finished_at'] = receipt['finished_at']
            final['evaluation_elapsed_s'] = receipt['elapsed_s']
            output.flush()
            os.fsync(output.fileno())
            staging.replace(journal)
            summary.update(final)
        finally:
            staging.unlink(missing_ok=True)


def recover(run, summary_file, cfg, pending, cases, wait_until=None):
    journal = common.contained(run, pending['details_file'])
    scores = [r['score'] for r in receipts.settled(run, pending, cases[:pending.get('prefix', {}).get('cases', 0)])
              if r['valid']]
    _collect(pending, journal, cases, wait_until, scores)
    receipts.write_completion(summary_file, journal, pending.get('config_sha', common.digest(cfg)), pending)


def execute(summary: receipts.MeasurementSummary, journal, scores, task, source, run, dataset, config, cases,
            run_deadline, evaluation_end, reserve_s):
    job = dict(id=uuid.uuid4().hex, key=summary['request_sha256'], destination=summary['execution'],
               worker=common.sha(ssh.WORKER))
    relative = dataset['manifest']['cases_file']
    spec = ssh.prepare(job, task, source, common.contained(common.delivery_root(run, dataset), relative),
                       dataset['files'][relative], summary['trace_retention'], config['compute']['limits'],
                       run_deadline, evaluation_end, reserve_s)
    spec['skip_cases'] = summary['completed_cases']
    summary['remote_job'] = job
    common.write_json(journal.with_name('summary.json'), summary)
    try:
        ssh.call(job, 'submit', job['id'], data=json.dumps(spec).encode())
    except (RuntimeError, OSError, TimeoutError, subprocess.SubprocessError):
        # A lost acknowledgement can still mean the job started. Query its original ID.
        pass
    try:
        _collect(summary, journal, cases, evaluation_end + 5, scores)
    except Exception as exc:
        raise RemoteReceiptPending(
            f"SSH job {job['id']}: {exc}. Retrieve with anysolv result reconcile "
            f"{config['run_id']} --evaluation {summary['evaluation_id']}") from exc
