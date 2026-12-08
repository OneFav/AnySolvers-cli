"""Persisted batch configuration and the local part of the delivery ledger."""
from copy import deepcopy
from pathlib import Path
from typing import TypedDict

from anysolvers.core.io import digest, read_yaml, write_json


class _PreflightFields(TypedDict, total=False):
    request_id: str


class WaitInterval(_PreflightFields):
    started_at: str
    finished_at: str | None


class _SessionFields(TypedDict, total=False):
    preflight_waits: dict[str, WaitInterval]
    downtime: dict[str, WaitInterval]
    researcher: dict
    budget_notice: str
    finished_at: str


class SessionState(_SessionFields):
    session_id: str
    actor: str
    status: str
    started_at: str
    activated_at: str | None
    evaluation_waits: dict[str, WaitInterval]


class _SnapshotFields(TypedDict, total=False):
    extensions: dict
    accepted_run_document: dict
    benchmark_snapshot: str
    method: dict


class BatchState(_SnapshotFields):
    schema_version: int
    config_sha: str
    configuration: dict
    created_at: str
    sessions: list[SessionState]
    deliveries: dict[str, dict[str, dict]]
    evaluations: dict[str, str]
    selection: dict | None


def exchange_records(state: BatchState) -> dict:
    return state.get('extensions', {}).get('research_exchange', {})


def accept_configuration(state: BatchState, document: dict, cfg: dict, lock: dict) -> bool:
    """Apply one accepted configuration to the in-memory ledger before publishing it."""
    if digest(document) != lock['document_sha']:
        raise ValueError('configuration lock differs from proposed run.yaml')
    config_sha = digest(cfg)
    changed = state.get('configuration') != lock or state.get('config_sha') != config_sha
    if 'benchmark_snapshot' in state or 'accepted_run_document' in state:
        changed = changed or state.get('accepted_run_document') != document
        state['accepted_run_document'] = deepcopy(document)
    state['configuration'] = lock
    state['config_sha'] = config_sha
    return changed


def accepted_document(run: Path, state: BatchState) -> dict:
    expected = state['configuration']['document_sha']
    document = state.get('accepted_run_document')
    if document is not None and digest(document) == expected:
        return document
    # Older binds updated the digest and run.yaml but left the snapshot stale.
    document = read_yaml(run / 'run.yaml')
    if digest(document) != expected:
        raise ValueError('restore the accepted run.yaml (document_sha ' + expected + ')')
    return document


def save_state(run_dir: Path, state: BatchState) -> None:
    # Shared inputs are joined when reading. Only batch-owned records belong on disk.
    stored = dict(state)
    if 'deliveries' in state:
        stored['deliveries'] = {
            kind: {key: record for key, record in records.items() if record.get('scope') != 'initialization'}
            for kind, records in state['deliveries'].items()
        }
    write_json(Path(run_dir) / 'state.json', stored)
