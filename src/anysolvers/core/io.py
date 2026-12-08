"""Strict document readers, durable file replacement and POSIX directory locks."""
import contextlib
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

import yaml


def unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('duplicate key: ' + str(key))
        obj[key] = value
    return obj


def parse_json(text):
    def finite(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError('nonfinite JSON number')
        return number
    return json.loads(text, object_pairs_hook=unique, parse_float=finite,
                      parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))


def read_json(path):
    return parse_json(Path(path).read_text())


class StrictLoader(yaml.SafeLoader):
    pass


def _mapping(loader, node):
    return unique([(loader.construct_object(k), loader.construct_object(v)) for k, v in node.value])


StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def read_yaml(path):
    return yaml.load(Path(path).read_text(), Loader=StrictLoader)


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def sha(path):
    checksum = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(chunk)
    return checksum.hexdigest()


def write_json(path, obj):
    path = Path(path)
    data = json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    atomic_write(path, data.encode('utf-8'))


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def atomic_write(path, data):
    """Durable replacement: file contents before rename, directory before acknowledgement."""
    path = Path(path)
    missing = []
    parent = path.parent
    while not parent.exists():
        missing.append(parent)
        parent = parent.parent
    path.parent.mkdir(parents=True, exist_ok=True)
    for directory in reversed(missing):
        sync_directory(directory.parent)
    temp = None
    try:
        with tempfile.NamedTemporaryFile('wb', dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)
        sync_directory(path.parent)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def contained(root, relative):
    root = Path(root).resolve()
    relative = Path(relative)
    if relative.is_absolute() or '..' in relative.parts or not relative.parts:
        raise ValueError('expected a contained relative path')
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError('symlink is not allowed: ' + str(relative))
    if not current.resolve().is_relative_to(root):
        raise ValueError('path escapes root')
    return current


@contextlib.contextmanager
def directory_lock(directory, exclusive=True):
    """Lock a package or batch directory without adding a lock file to it."""
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(descriptor, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('another study or benchmark initialization is active') from None
        yield
    finally:
        os.close(descriptor)


@contextlib.contextmanager
def mutation(run_dir, wait=False):
    with (Path(run_dir) / '.mutation.lock').open('a+') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            raise ValueError('another evaluation or file operation is active')
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
