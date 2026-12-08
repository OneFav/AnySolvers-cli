"""Content-addressed solver bytes and the sealed measurement index for one batch."""
import hashlib
from pathlib import Path

from anysolvers.core import common as c


def validate_descriptor(descriptor):
    """Validate the exact command and portable file inventory sealed in program.json."""
    from pathlib import PurePosixPath
    import re

    if (not isinstance(descriptor, dict) or set(descriptor) != {'schema_version', 'argv', 'files'}
            or type(descriptor['schema_version']) is not int or descriptor['schema_version'] != 1):
        raise ValueError('invalid program descriptor')
    argv = descriptor['argv']
    if (not isinstance(argv, list) or not argv or not all(isinstance(arg, str) and '\x00' not in arg for arg in argv)
            or not argv[0]):
        raise ValueError('expected a nonempty command argument vector')
    files = descriptor['files']
    if not isinstance(files, dict):
        raise ValueError('expected a mapping of program files')
    for name, info in files.items():
        if not isinstance(name, str):
            raise ValueError('invalid program file path')
        path = PurePosixPath(name)
        if (not path.parts or path.is_absolute() or '..' in path.parts or str(path) != name
                or '\x00' in name or '\\' in name):
            raise ValueError('invalid program file path: ' + name)
        if (not isinstance(info, dict) or set(info) != {'sha', 'executable'}
                or type(info['executable']) is not bool or not isinstance(info['sha'], str)
                or not re.fullmatch(r'[0-9a-f]{64}', info['sha'])):
            raise ValueError('invalid program file metadata: ' + name)
        if any(str(parent) in files for parent in path.parents):
            raise ValueError('program file also used as a directory: ' + name)


def freeze_source(run, source, purpose):
    if isinstance(source, dict):
        # Registration already froze the command and all of its files. Reuse
        # that snapshot across measurements, including the selected holdout.
        return str(Path(source['descriptor']).relative_to(run))
    data = source.encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()
    area = "final" if purpose == "final" else "research"
    relative = f"{area}/snapshots/{digest}.py"
    path = c.contained(run, relative)
    # Admission holds the batch mutation lock. A retry may adopt an identical
    # object left before registration, but must never replace a different one.
    if path.exists():
        if c.sha(path) != digest:
            raise ValueError("frozen solver source changed")
    else:
        c.atomic_write(path, data)
    return relative


def _frozen_bytes(path, expected_sha):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_sha:
        raise ValueError("frozen solver source changed")
    return data


def _command(path, data, digest):
    descriptor = c.parse_json(data)
    validate_descriptor(descriptor)
    root = c.contained(path.parent, 'files')
    for name, ref in descriptor['files'].items():
        payload = c.contained(root, name)
        if (not payload.is_file() or bool(payload.stat().st_mode & 0o111) != ref['executable']
                or c.sha(payload) != ref['sha']):
            raise ValueError('frozen program file changed: ' + name)
    return {**descriptor, 'root': str(root), 'descriptor': str(path), 'sha': digest}


def command_source(path, expected_sha):
    """Return the verified command and the local paths needed to stage it."""
    return _command(path, _frozen_bytes(path, expected_sha), expected_sha)


def snapshot_bytes(run, summary):
    path = c.contained(run, summary["source_snapshot"])
    data = _frozen_bytes(path, summary["source_sha"])
    if path.name == 'program.json':
        _command(path, data, summary['source_sha'])
    return data


def verified(run, state, eid):
    """Read the terminal summary revision committed with its case journal."""
    path = c.contained(run, state["evaluations"][eid])
    seal = state.get("evaluation_hashes", {}).get(eid)
    if not seal:
        raise ValueError("unsealed evaluation requires reconciliation: " + eid)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != seal["summary_sha"]:
        raise ValueError("sealed evaluation summary changed: " + eid)
    summary = c.parse_json(data)
    if summary["evaluation_id"] != eid:
        raise ValueError("evaluation ID mismatch")
    if c.sha(c.contained(run, summary["details_file"])) != seal["results_sha"]:
        raise ValueError("sealed evaluation records changed: " + eid)
    if "source_snapshot" in summary:
        snapshot_bytes(run, summary)
    return summary
