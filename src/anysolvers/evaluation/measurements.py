"""Budgeted, non-replaying measurements; local and SSH execution."""
from __future__ import annotations

import datetime as dt
import contextlib
import copy
import fcntl
import hashlib
from pathlib import Path
import time

from anysolvers.core import common, ledger
from anysolvers.evaluation import executor, local, receipts, remote_jobs, retention, ssh
from anysolvers.evaluation.receipts import details
from anysolvers.results import holdout
from anysolvers.core.module_runtime import invoke

CASE_OVERHEAD_RESERVE_S = 1


class EvaluationNotStarted(ValueError):
    """Admission ended before this invocation registered a measurement."""
    evaluation_not_started = True


def resource_contract():
    return {'case_overhead_reserve_s': CASE_OVERHEAD_RESERVE_S,
            'max_parallel_evaluations': executor.MAX_PARALLEL_EVALUATIONS}


def preflight(target=None):
    if target and target['mode'] == 'local' and 'python' in target:
        local.executable(target['python'])
    ssh.preflight(ssh.target(target))


def _remaining(config):
    created = dt.datetime.fromisoformat(config["created_at"].replace("Z", "+00:00"))
    if created.tzinfo is None:
        raise ValueError("created_at must include a timezone")
    elapsed = (dt.datetime.now(dt.timezone.utc) - created).total_seconds()
    return config["budgets"]["run_wall_s"] - max(0, elapsed)


def _read_pinned(root, relative, expected):
    data = common.contained(root, relative).read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("sealed file changed: " + relative)
    return data


def _inputs(run, config, state, candidate_id, dataset_id, load_callbacks=None):
    dataset = state["deliveries"]["dataset"][dataset_id]
    manifest = dataset["manifest"]
    if 'compact_environment' not in dataset:
        common.validate("dataset", manifest, config)
    if manifest["dataset_id"] != dataset_id or manifest["task_id"] != config["task"]["task_id"]:
        raise ValueError("dataset identity or task mismatch")
    relative = manifest["cases_file"]
    data = _read_pinned(common.delivery_root(run, dataset), relative, dataset["files"][relative])
    cases = [common.parse_json(line) for line in data.decode().splitlines() if line.strip()]
    if (not cases or (config["budgets"]["max_cases_per_dataset"] is not None
            and len(cases) > config["budgets"]["max_cases_per_dataset"])):
        raise ValueError("dataset exceeds case budget or is empty")
    task = common.benchmark_environment(run, config, state, dataset, load_callbacks=load_callbacks)
    if task.protocol['kind'] == 'episode' and task.protocol['action_wall_s'] > config['compute']['limits']['wall_s']:
        raise ValueError('episode action budget exceeds the configured case wall budget')
    seen = set()
    for case in cases:
        common.validate("case_row", case, config)
        if case["case_id"] in seen:
            raise ValueError("duplicate case_id")
        seen.add(case["case_id"])
        task.validate_input(copy.deepcopy(case["input"]))
    if candidate_id == "baseline":
        source_sha = task.baseline_sha
        source = _read_pinned(task.baseline_path.parent, task.baseline_path.name, source_sha).decode()
        candidate = {"baseline_sha": source_sha}
    else:
        candidate = state["deliveries"]["candidate"][candidate_id]
        candidate_manifest = candidate["manifest"]
        common.validate("candidate", candidate_manifest, config)
        if candidate_manifest["candidate_id"] != candidate_id or candidate_manifest["task_id"] != config["task"]["task_id"]:
            raise ValueError("candidate identity or task mismatch")
        relative = candidate_manifest["source_file"]
        root = common.delivery_root(run, candidate)
        source_sha = candidate['files'][relative]
        selection = state.get("selection") or {}
        if (manifest["purpose"] == "final" and candidate_id == selection.get("candidate_id")
                and "source_snapshot" in selection):
            anchor = ledger.verified(run, state, selection["evaluation_id"])
            if (anchor["candidate_id"] != candidate_id or anchor["source_sha"] != source_sha
                    or anchor["source_sha"] != selection["source_sha"]
                    or anchor["source_snapshot"] != selection["source_snapshot"]):
                raise ValueError("frozen candidate no longer matches its anchor measurement")
            root, relative = run, anchor['source_snapshot']
        if candidate_manifest.get('entrypoint') == 'command':
            source = ledger.command_source(common.contained(root, relative), source_sha)
        else:
            source = _read_pinned(root, relative, source_sha).decode()
    request = {"candidate_id": candidate_id, "candidate": candidate, "source_sha": source_sha,
               "dataset_id": dataset_id, "dataset": dataset,
               "compute": config["compute"], "execution": ssh.target(config["compute"].get("target")),
               "task": config["task"],
               "benchmark_signature": task.signature, "trace_retention": retention.policy(config)}
    return source, source_sha, manifest, cases, task, request


def _case_key(request):
    fields = {key:request[key] for key in ('source_sha','benchmark_signature','trace_retention')}
    fields['limits'] = request['compute']['limits']
    python = local.configured_python(request)
    if python:
        fields['local_python'] = python
    return common.digest(fields)


def _same_case_key(request, existing, state):
    dataset = request['dataset']
    cases_sha = dataset['files'][dataset['manifest']['cases_file']]
    if existing.get('cases_sha', cases_sha) != cases_sha:
        return False
    key = existing.get('case_key')
    if key == _case_key(request):
        return True
    if 'compact_environment' not in dataset and dataset['manifest'].get('benchmark_file') != '@anchor':
        return False
    # These pinned scorer revisions were verified to have identical Python syntax trees.
    # The remaining components of the stored case key must still match the current request.
    return any(key == _case_key({**request, 'benchmark_signature': signature})
               for signature in state.get('equivalent_benchmark_signatures', ()))


def _previous(run, state, owner=None):
    summaries = {}
    for evaluation_id, relative in state["evaluations"].items():
        path = common.contained(run, relative)
        summary = common.read_json(path)
        if summary["status"] not in ("completed", "failed"):
            if (summary["status"] == "running" and evaluation_id != owner
                    and summary.get("cleanup_confirmed") and not summary.get("infrastructure_error")
                    and evaluation_active(run, evaluation_id)):
                summaries[evaluation_id] = summary
                continue
            raise ValueError("incomplete evaluation requires manual reconciliation; execution is blocked")
        if summary["cleanup_confirmed"] is not True or summary.get("infrastructure_error"):
            raise ValueError("unknown cleanup requires manual reconciliation; execution is blocked")
        summaries[evaluation_id] = ledger.verified(run, state, evaluation_id)
    return summaries


def _evaluation_lock_path(run, evaluation_id):
    common.identifier(evaluation_id)
    return run / 'research/.evaluation-locks' / (evaluation_id + '.lock')


def evaluation_active(run, evaluation_id):
    """A running record is live only while its own process holds its lease."""
    path = _evaluation_lock_path(run, evaluation_id)
    if not path.exists():
        return False
    with path.open('rb') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(stream, fcntl.LOCK_UN)
        return False


@contextlib.contextmanager
def _request_lock(path, deadline=None, shared=False, wait=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+') as stream:
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        while True:
            try:
                fcntl.flock(stream, mode | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not wait:
                    raise ValueError('a measurement is active. Researchers can queue a candidate with anysolv eva')
                if deadline is not None and time.monotonic() >= deadline:
                    raise EvaluationNotStarted('run_wall_s admission deadline reached while queued')
                time.sleep(.025)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def _research_admission(run, config, state, session_id, evaluation_id,
                        candidate_id, dataset_id, probe):
    if session_id is None:
        return
    from anysolvers.research import runtime as research_impl
    invoke(config, 'research', research_impl.admit, config, state, session_id)
    records = invoke(config, 'research', research_impl.audit, run, config, state)
    matching = [r for r in records.values() if r['kind'] == 'request'
                and r['session_id'] == session_id
                and r['payload']['evaluation_id'] == evaluation_id
                and r['payload']['candidate_id'] == candidate_id
                and r['payload']['dataset_id'] == dataset_id
                and r['payload']['probe'] == probe]
    if len(matching) != 1:
        raise ValueError('research evaluation requires its registered request')
    response = records.get(matching[0]['record_id'] + '-response')
    if response and response['payload'].get('status') == 'not_started':
        raise EvaluationNotStarted('research request was closed before execution')
    candidate = state['deliveries']['candidate'].get(candidate_id)
    dataset = state['deliveries']['dataset'].get(dataset_id)
    if (not candidate or candidate['manifest']['session_id'] != session_id
            or not dataset or dataset['manifest']['purpose'] not in ('anchor', 'challenge')):
        raise ValueError('research evaluation requires own candidate and development dataset')


def _evaluation_budget(config, count):
    value = config['compute'].get('evaluation_wall_s',
                                  (config['compute']['limits']['wall_s'] + CASE_OVERHEAD_RESERVE_S) * count)
    if type(value) is not int or value <= 0:
        raise ValueError('evaluation_wall_s must be a positive integer')
    return value


def retry(run_id, evaluation_id, remote_stopped=False):
    run, _, state = common.load_run(run_id)
    common.identifier(evaluation_id)
    if evaluation_id not in state['evaluations']:
        raise ValueError('unknown evaluation ID')
    original = common.read_json(common.contained(run, state['evaluations'][evaluation_id]))
    return evaluate(run_id, original['candidate_id'], original['dataset_id'], evaluation_id,
                    original['probe'], repair=True, remote_stopped=remote_stopped)


def _execute_local(summary, journal, scores, cases, source, task, limits, slot, candidate_python,
                   run_deadline, evaluation_end):
    deadline = min(run_deadline, evaluation_end)
    for case in cases[summary["completed_cases"] :]:
        now = time.monotonic()
        if now >= run_deadline:
            summary.update(status="failed", error='run_wall_budget')
            break
        # Never shrink a case's fixed limits to spend the last seconds.
        if evaluation_end - now < limits['wall_s'] + CASE_OVERHEAD_RESERVE_S:
            summary.update(status="failed", error='evaluation_wall_budget')
            break
        receipts.append(journal, {"type": "attempt", "case_id": case["case_id"], "at": common.utc(),
                          "input_sha": common.digest(case["input"]), "source_sha": summary["source_sha"]})
        try:
            if task.protocol['kind'] == 'episode':
                result = executor.execute_episode(source, case["input"],
                    limits, task, common.ROOT / "runs/.evaluation.lock",
                    max_steps=task.protocol['max_steps'], action_wall_s=task.protocol['action_wall_s'],
                    deadline_monotonic=deadline, evaluation_slot_token=slot, python=candidate_python)
            else:
                result = executor.execute(source, case["input"],
                    limits, task.score, common.ROOT / "runs/.evaluation.lock",
                    deadline_monotonic=deadline, evaluation_slot_token=slot, python=candidate_python)
        except Exception as exc:
            # An unexpected helper failure has unknown cleanup state; never retry.
            result = {"valid": False, "score": None, "solution": None, "metrics": {},
                      "infrastructure_error": True, "cleanup_confirmed": False,
                      "wall_s": None, "queue_wait_s": None, "error": str(exc)[:1000]}
        result = retention.retain(result, summary["trace_retention"])
        receipts.append(journal, {"type": "result", "case_id": case["case_id"], "at": common.utc(), "result": result})
        receipts.record_score(summary, scores, result)
        if summary["status"] == "failed":
            break
        common.write_json(journal.with_name("summary.json"), summary)
    if time.monotonic() > evaluation_end and summary['status'] == 'running':
        summary.update(status='failed', error='evaluation_wall_budget')
    receipts.finish(summary, scores)


def evaluate(run_id, candidate_id, dataset_id, evaluation_id, probe=False, task_dir=None, research_session=None, repair=False, remote_stopped=False):
    from anysolvers.research import runtime as research_impl
    common.run_identifier(run_id)
    for value in (candidate_id, dataset_id, evaluation_id):
        common.identifier(value)
    run = common.run_path(run_id)
    queued_at = time.monotonic()
    with common.mutation(run, wait=research_session is not None):
        _, cfg, state = common.load_run(run_id)
        _research_admission(run, cfg, state, research_session, evaluation_id,
                            candidate_id, dataset_id, probe)
        if task_dir is not None and Path(task_dir).resolve() != common.contained(common.ROOT, cfg["task"]["path"]).parent:
            raise ValueError('task-local entry point does not match this run')
        with local.callbacks(local.configured_python(cfg)) as load_callbacks:
            _, source_sha, manifest, _, _, initial_request = _inputs(run, cfg, state, candidate_id, dataset_id, load_callbacks)
        invoke(cfg, 'final', holdout.gate, cfg, state, manifest, candidate_id, source_sha, probe)
        initial_sha = common.digest({**initial_request, 'probe': probe})
        admission_deadline = time.monotonic() + max(0, _remaining(cfg))
    # The old run-wide lock remains a shared compatibility gate. Independent
    # snapshots hold separate leases, while equal snapshots and IDs serialize.
    with contextlib.ExitStack() as leases:
        leases.enter_context(_request_lock(run / 'research/.measurement.lock',
                                           admission_deadline, shared=True, wait=research_session is not None))
        leases.enter_context(_request_lock(run / 'research/.snapshot-locks' / (initial_sha + '.lock'),
                                           admission_deadline, wait=research_session is not None))
        leases.enter_context(_request_lock(_evaluation_lock_path(run, evaluation_id), admission_deadline,
                                           wait=research_session is not None))
        # On a lost SSH connection, fetch the original job, even if the caller's
        # environment now selects a different host. Never dispatch a second job.
        with common.mutation(run, wait=research_session is not None):
            _, config, state = common.load_run(run_id)
            relative = state['evaluations'].get(evaluation_id)
            existing = common.read_json(common.contained(run, relative)) if relative else {}
        stale = evaluation_id in state.get("stale_evaluations", [])
        if existing and not repair:
            # An explicit ID always identifies its original machine.
            request = {**initial_request, 'execution': existing.get('execution'), 'probe': probe}
            if stale:
                raise ValueError(f'score requires anysolv result retry {run_id} --evaluation {evaluation_id}')
            if common.digest(request) != existing['request_sha256']:
                same_intent = (existing['candidate_id'] == candidate_id and existing['dataset_id'] == dataset_id
                               and existing['probe'] == probe and existing['source_sha'] == source_sha
                               and ('execution' not in existing or _same_case_key(request, existing, state)))
                if not same_intent:
                    raise ValueError('evaluation ID belongs to a different request')
            if evaluation_id in state.get('evaluation_hashes', {}):
                _previous(run, {**state, 'evaluations': {evaluation_id:relative}}, owner=evaluation_id)
                return {**existing, 'cached': True}
        if repair and not stale and existing.get('status') == 'completed':
            if evaluation_id in state.get('evaluation_hashes', {}):
                return {**existing, 'cached': True}
        if repair and not stale and relative and evaluation_id not in state.get('evaluation_hashes', {}):
            path = common.contained(run, relative)
            if (path.parent/'completion.json').is_file():
                saved = common.read_json(path.parent/'completion.json')['receipt']['summary']
                if not saved['infrastructure_error'] and saved['cleanup_confirmed']:
                    with common.mutation(run, wait=True):
                        _, cfg, current = common.load_run(run_id)
                        receipts.seal_receipt(run, cfg, current, evaluation_id, path)
                    if saved['status'] == 'completed':
                        return {**saved, 'cached': True}
        if existing.get('remote_job') and existing['status'] == 'running' and not (repair and remote_stopped):
            with local.callbacks(local.configured_python(config)) as load_callbacks:
                _, _, _, cases, _, _ = _inputs(run, config, state, candidate_id, dataset_id, load_callbacks)
            summary_file = common.contained(run, relative)
            if not (summary_file.parent / 'completion.json').exists():
                remote_jobs.recover(run, summary_file, config, existing, cases,
                                    time.monotonic() + existing['evaluation_wall_s'] + 5)
            with common.mutation(run, wait=True):
                _, config, state = common.load_run(run_id)
                receipts.seal_receipt(run, config, state, evaluation_id, summary_file, allow_failed=repair)
                recovered = common.read_json(summary_file)
                if not repair or (not stale and recovered['status'] == 'completed'):
                    return {**recovered, 'cached': True}
        with common.mutation(run, wait=research_session is not None):
            run, config, state = common.load_run(run_id)
            _research_admission(run, config, state, research_session, evaluation_id,
                                candidate_id, dataset_id, probe)
            if task_dir is not None and Path(task_dir).resolve() != common.contained(common.ROOT, config["task"]["path"]).parent:
                raise ValueError("task-local entry point does not match this run")
            python = local.configured_python(config)
            candidate_python = local.executable(python) if python else None
            load_callbacks = leases.enter_context(local.callbacks(candidate_python))
            source, source_sha, manifest, cases, task, request = _inputs(run, config, state, candidate_id, dataset_id, load_callbacks)
            invoke(config, 'final', holdout.gate, config, state, manifest, candidate_id, source_sha, probe)
            request_sha = common.digest({**request, "probe": probe})
            if request_sha != initial_sha:
                raise ValueError('evaluation inputs changed while queued')
            prior_state = state
            if repair:
                # Other orphaned evaluations can be repaired independently.
                prior_state = {**state, 'evaluations': {}}
            previous = _previous(run, prior_state, owner=evaluation_id)
            for summary in previous.values():
                if summary["evaluation_id"] not in state.get("stale_evaluations", []) and summary["request_sha256"] == request_sha:
                    return {**summary, "cached": True}
            budgets = config["budgets"]
            requests = invoke(config, 'research', research_impl.audit, run, config, state)
            reserved = {r['payload']['evaluation_id']: r['payload'] for k, r in requests.items()
                        if r['kind'] == 'request' and k+'-response' not in requests
                        and r['payload']['evaluation_id'] not in state['evaluations']}
            if evaluation_id in reserved:
                if research_session is None:
                    raise ValueError('evaluation ID reserved by a researcher request')
                del reserved[evaluation_id]  # This request consumes its own reservation.
            queued = reserved.values()
            if (not repair and budgets["evaluation_calls"] is not None
                    and len(state["evaluations"]) + len(queued) >= budgets["evaluation_calls"]):
                raise ValueError("evaluation_calls budget exhausted")
            if probe and not repair and (sum(bool(common.read_json(common.contained(run, path))["probe"])
                             for path in state["evaluations"].values()) + sum(q['probe'] for q in queued)) >= budgets["probe_calls"]:
                raise ValueError("probe_calls budget exhausted")
            remaining = _remaining(config)
            if remaining <= 0:
                raise EvaluationNotStarted("run_wall_s budget exhausted; no new measurement admitted")
            run_deadline = time.monotonic() + remaining
            evaluation_budget = _evaluation_budget(config, len(cases))
            capacity = config['compute'].get('max_parallel_evaluations', 3)
            kind = "final_evaluation" if manifest["purpose"] == "final" else "evaluation"
            directory = common.contained(run, common.output_relative(run_id, kind, evaluation_id))
            scores = []
            settled = ()
            if repair:
                existing = common.read_json(common.contained(run, relative))
                # Transport and aggregate budget changes preserve per-case evidence.
                same_cases = _same_case_key(request, existing, state)
                if 'case_key' not in existing:
                    same_cases = common.digest({**request, 'execution':existing.get('execution'),
                                                'probe':probe}) == existing['request_sha256']
                if same_cases and not stale:
                    settled = receipts.settled(run, existing, cases)
            directory = receipts.prepare_attempt(run, state, evaluation_id, directory, request_sha,
                                                 previous=existing if repair else None)
            summary_file, journal = directory / "summary.json", directory / "results.jsonl"
            summary: receipts.MeasurementSummary = {
                "evaluation_id": evaluation_id, "status": "running", "request_sha256": request_sha,
                "candidate_id": candidate_id, "source_sha": source_sha, "dataset_id": dataset_id,
                "dataset_purpose": manifest["purpose"], "probe": probe, "task_id": config["task"]["task_id"],
                "trace_retention": retention.policy(config), "execution": request["execution"],
                "total_cases": len(cases), "completed_cases": 0, "valid_cases": 0, "all_valid": False,
                "score": None, "infrastructure_error": False, "cleanup_confirmed": True,
                "wall_s": 0.0, "queue_wait_s": 0.0, "admission_queue_wait_s": time.monotonic() - queued_at,
                "evaluation_wall_s": evaluation_budget, "evaluation_elapsed_s": 0.0,
                "started_at": common.utc(), "finished_at": None, "details_file": str(journal.relative_to(run)),
                "source_snapshot": ledger.freeze_source(run, source, manifest["purpose"]),
                "case_key": _case_key(request), "cases_sha": request["dataset"]["files"][manifest["cases_file"]],
                "config_sha": common.digest(config),
            }
            for result in settled:
                receipts.record_score(summary, scores, result)
            if summary['completed_cases']:
                summary['prefix'] = {'summary':relative, 'cases':summary['completed_cases']}
            receipts.register(run, state, summary_file, summary)
        evaluation_started = None
        try:
            slot = leases.enter_context(executor.evaluation_slot(
                common.ROOT / "runs/.evaluation.lock", capacity, deadline_monotonic=run_deadline))
            summary['admission_queue_wait_s'] = time.monotonic() - queued_at
            with common.mutation(run, wait=True):
                _, fresh, current = common.load_run(run_id)
                _research_admission(run, fresh, current, research_session, evaluation_id,
                                    candidate_id, dataset_id, probe)
                # Inspect every other live/finished evaluation after waiting. An
                # infrastructure fault that happened in the queue still blocks.
                others = {**current, 'evaluations': {key: value for key, value
                          in current['evaluations'].items() if key != evaluation_id}}
                if not repair:
                    _previous(run, others)
            evaluation_started = time.monotonic()
            evaluation_end = evaluation_started + evaluation_budget
            if request['execution']['mode'] == 'ssh':
                remote_jobs.execute(summary, journal, scores, task, source, run,
                                    current['deliveries']['dataset'][dataset_id], config, cases,
                                    run_deadline, evaluation_end, CASE_OVERHEAD_RESERVE_S)
            else:
                _execute_local(summary, journal, scores, cases, source, task, config['compute']['limits'],
                               slot, candidate_python, run_deadline, evaluation_end)
        except remote_jobs.RemoteReceiptPending:
            raise
        except executor._AdmissionClosed as exc:
            summary.update(status="failed", error=str(exc), all_valid=False, score=None)
        except Exception as exc:
            summary.update(status="failed", infrastructure_error=True, all_valid=False,
                           score=None, error=str(exc)[:1000])
        if evaluation_started is not None:
            summary['evaluation_elapsed_s'] = time.monotonic() - evaluation_started
        with common.mutation(run, wait=True):
            _, fresh_config, state = common.load_run(run_id)
            if fresh_config != config:
                raise ValueError("configuration changed while measuring; reconcile before retry")
            ledger.snapshot_bytes(run, summary)
            summary["finished_at"] = common.utc()
            receipts.write_completion(summary_file, journal, common.digest(config), summary)
            receipts.publish(run, state, summary_file, summary)
            common.event(run, "evaluation_finished", evaluation_id=evaluation_id, status=summary["status"])
        return summary


def reconcile(run_id, evaluation_id):
    """Publish an original terminal receipt after a lost state commit; never solve."""
    common.identifier(evaluation_id)
    run = common.run_path(run_id)
    # Hold the same lease as execution, not just a racy process-status check.
    with _request_lock(_evaluation_lock_path(run, evaluation_id)):
        with common.mutation(run):
            _, cfg, state = common.load_run(run_id)
            if evaluation_id not in state['evaluations']:
                raise ValueError('unknown evaluation; no original registered intent')
            summary_file = common.contained(run, state['evaluations'][evaluation_id])
            receipt_file = summary_file.parent / 'completion.json'
            if not receipt_file.is_file():
                pending = common.read_json(summary_file)
                if pending.get('remote_job') and pending['status'] == 'running':
                    dataset = state['deliveries']['dataset'][pending['dataset_id']]
                    relative = dataset['manifest']['cases_file']
                    data = _read_pinned(common.delivery_root(run, dataset), relative, dataset['files'][relative])
                    rows = [common.parse_json(line) for line in data.splitlines() if line.strip()]
                    remote_jobs.recover(run, summary_file, cfg, pending, rows)
            return receipts.seal_receipt(run, cfg, state, evaluation_id, summary_file)
