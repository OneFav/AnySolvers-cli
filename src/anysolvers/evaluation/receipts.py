"""Record case attempts, publish terminal receipts, and recover their batch ledger entries."""
import itertools
import json
import math
import os
from typing import Literal, TypedDict
import uuid

from anysolvers.core import common, ledger


class _OptionalSummaryFields(TypedDict, total=False):
    # Some fields only appear on a retry, on completion, or in newer receipt formats.
    case_key: str
    cases_sha: str
    config_sha: str
    source_snapshot: str
    execution: dict
    results_sha: str
    prefix: dict
    remote_job: dict
    error: str


class MeasurementSummary(_OptionalSummaryFields):
    evaluation_id: str
    request_sha256: str
    candidate_id: str
    source_sha: str
    dataset_id: str
    dataset_purpose: str
    probe: bool
    task_id: str
    trace_retention: str
    details_file: str
    started_at: str
    finished_at: str | None
    status: Literal["running", "failed", "completed"]
    total_cases: int
    completed_cases: int
    valid_cases: int
    all_valid: bool
    score: float | None
    infrastructure_error: bool
    cleanup_confirmed: bool
    wall_s: float | None
    queue_wait_s: float | None
    admission_queue_wait_s: float
    evaluation_wall_s: int
    evaluation_elapsed_s: float | None


def append(path, record):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, allow_nan=False, separators=(",", ":")) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def record_score(summary: MeasurementSummary, scores, result):
    summary["completed_cases"] += 1
    for field in ("wall_s", "queue_wait_s"):
        summary[field] = (summary[field] + result[field]
                          if summary[field] is not None and result[field] is not None else None)
    summary["infrastructure_error"] |= result["infrastructure_error"]
    summary["cleanup_confirmed"] &= result["cleanup_confirmed"]
    accepted = result["valid"] and not result["infrastructure_error"] and result["cleanup_confirmed"]
    if accepted and type(result["score"]) in (int, float) and math.isfinite(result["score"]):
        scores.append(result["score"])
        summary["valid_cases"] += 1
    if result["infrastructure_error"] or not result["cleanup_confirmed"] or result.get("admission_closed"):
        summary.update(status="failed", error=result.get("error", "execution_failure"))


def finish(summary: MeasurementSummary, scores):
    if summary["status"] == "running":
        summary["status"] = "completed"
    summary["all_valid"] = (summary["status"] == "completed" and len(scores) == summary["total_cases"]
                            and not summary["infrastructure_error"] and summary["cleanup_confirmed"])
    if summary["all_valid"]:
        summary["score"] = math.fsum(score / len(scores) for score in scores)


def records(run, summary: MeasurementSummary, tolerate_partial=False):
    """Follow prior verified case prefixes; each attempt stores only its new rows."""
    prefix = summary.get('prefix')
    if prefix:
        parent = common.read_json(common.contained(run, prefix['summary']))
        yield from itertools.islice(records(run, parent, True), 2 * prefix['cases'])
    with common.contained(run, summary['details_file']).open('rb') as stream:
        for line in stream:
            if tolerate_partial and not line.endswith(b'\n'):
                break
            yield common.parse_json(line)


def settled(run, summary: MeasurementSummary, cases):
    journal = iter(records(run, summary, True))
    for case in cases:
        attempt = next(journal, None)
        if attempt is None:
            break
        if (attempt['type'] != 'attempt' or attempt['case_id'] != case['case_id']
                or attempt['input_sha'] != common.digest(case['input'])
                or attempt['source_sha'] != summary['source_sha']):
            raise ValueError('case journal differs from registered evaluation')
        row = next(journal, None)
        if row is None:
            break
        if row['type'] != 'result' or row['case_id'] != case['case_id']:
            raise ValueError('result differs from registered attempt')
        result = row['result']
        if result['infrastructure_error'] or not result['cleanup_confirmed'] or result.get('admission_closed'):
            break
        yield result


def prepare_attempt(run, state, evaluation_id, directory, request_sha, previous=None):
    """Retain a prior attempt on retry, or adopt a draft that never started."""
    if previous is not None:
        relative = state['evaluations'][evaluation_id]
        history = state.setdefault('evaluation_history', {}).setdefault(evaluation_id, [])
        history.append(dict(summary=relative, summary_sha=common.sha(common.contained(run, relative)),
                            results_sha=common.sha(common.contained(run, previous['details_file']))))
        state.setdefault('evaluation_hashes', {}).pop(evaluation_id, None)
        stale = state.get('stale_evaluations', [])
        if evaluation_id in stale:
            stale.remove(evaluation_id)
        directory = directory / ('retry-' + uuid.uuid4().hex[:12])
    elif directory.is_dir():
        names = {p.name for p in directory.iterdir()}
        if not names <= {'results.jsonl', 'summary.json'}:
            raise ValueError('unregistered evaluation contains execution evidence')
        if 'results.jsonl' in names and (directory / 'results.jsonl').stat().st_size:
            raise ValueError('unregistered evaluation has recorded attempts')
        if 'summary.json' in names:
            draft = common.read_json(directory / 'summary.json')
            if draft['request_sha256'] != request_sha or draft.get('remote_job'):
                raise ValueError('unregistered evaluation belongs to another request')
    directory.mkdir(parents=True, exist_ok=previous is None)
    common.sync_directory(directory.parent)
    return directory


def register(run, state, summary_file, summary: MeasurementSummary):
    """Reserve this evaluation before any candidate process may start."""
    common.write_json(summary_file, summary)
    common.contained(run, summary['details_file']).touch(exist_ok=True)
    eid = summary['evaluation_id']
    state["evaluations"][eid] = str(summary_file.relative_to(run))
    common.save_state(run, state)
    common.event(run, "evaluation_started", evaluation_id=eid, probe=summary['probe'])


def write_completion(summary_file, journal, config_sha, summary: MeasurementSummary):
    """Commit a recoverable terminal receipt before publishing the ledger index."""
    summary['results_sha'] = common.sha(journal)
    receipt = dict(config_sha=config_sha, summary=summary)
    common.write_json(summary_file.parent / 'completion.json', dict(receipt=receipt, sha=common.digest(receipt)))


def publish(run, state, summary_file, summary: MeasurementSummary):
    """Publish both hashes with the summary. Callers hold the batch mutation lock."""
    common.write_json(summary_file, summary)
    state.setdefault("evaluation_hashes", {})[summary['evaluation_id']] = {
        "summary_sha": common.sha(summary_file), "results_sha": summary["results_sha"]}
    common.save_state(run, state)


def seal_receipt(run, cfg, state, evaluation_id, summary_file, allow_failed=False):
    receipt_file = summary_file.parent / 'completion.json'
    if not receipt_file.is_file():
        raise ValueError('unknown execution: no terminal receipt; replay is forbidden')
    saved = common.read_json(receipt_file)
    receipt = saved['receipt']
    known_configs = [common.digest(cfg), *state.get('previous_configurations', [])]
    if saved['sha'] != common.digest(receipt) or receipt['config_sha'] not in known_configs:
        raise ValueError('completion receipt changed or belongs to another implementation')
    summary = receipt['summary']
    current = common.read_json(summary_file)
    for key in ('evaluation_id', 'request_sha256', 'candidate_id', 'source_sha',
                'dataset_id', 'dataset_purpose', 'probe', 'details_file', 'started_at'):
        if summary[key] != current[key]:
            raise ValueError('completion receipt differs from original evaluation intent')
    if summary.get('source_snapshot') != current.get('source_snapshot'):
        raise ValueError('completion receipt differs from original source snapshot')
    if 'source_snapshot' in summary:
        ledger.snapshot_bytes(run, summary)
    if (summary['evaluation_id'] != evaluation_id
            or summary['status'] not in ('completed', 'failed') or not summary['finished_at']
            or (not allow_failed and (summary['infrastructure_error'] or not summary['cleanup_confirmed']))):
        raise ValueError('unknown cleanup or infrastructure error requires manual reconciliation')
    journal = common.contained(run, summary['details_file'])
    if common.sha(journal) != summary['results_sha']:
        raise ValueError('completion receipt journal changed')
    rows = list(records(run, summary))
    if len(rows) != 2 * summary['completed_cases']:
        raise ValueError('unmatched evaluation attempt; replay is forbidden')
    for attempt, result in zip(rows[::2], rows[1::2]):
        if (attempt['type'] != 'attempt' or result['type'] != 'result'
                or attempt['case_id'] != result['case_id']
                or (not allow_failed and (result['result']['infrastructure_error']
                                          or not result['result']['cleanup_confirmed']))):
            raise ValueError('unsettled evaluation attempt; replay is forbidden')
    cached = evaluation_id in state.get('evaluation_hashes', {})
    if cached and current != summary:
        raise ValueError('sealed evaluation differs from completion receipt')
    publish(run, state, summary_file, summary)
    return dict(evaluation_id=evaluation_id, reconciled=True, cached=cached, execution_started=False)


def details(run_id, evaluation_id, case_id=None):
    common.identifier(evaluation_id)
    run, _, state = common.load_run(run_id)
    summary = common.read_json(common.contained(run, state["evaluations"][evaluation_id]))
    journal = common.contained(run, summary["details_file"])
    if summary.get("results_sha") and common.sha(journal) != summary["results_sha"]:
        raise ValueError("evaluation journal changed")
    rows = list(records(run, summary))
    if case_id is not None:
        rows = [record for record in rows if record["case_id"] == case_id]
        if not rows:
            raise ValueError("unknown case ID")
    return {"summary": summary, "records": rows,
            "requires_rescoring": evaluation_id in state.get('stale_evaluations', [])}
