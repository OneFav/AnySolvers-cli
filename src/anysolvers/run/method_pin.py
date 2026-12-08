"""Method identity recorded at batch creation, independently of the user's default."""
import os
import re
import subprocess
from pathlib import Path

from anysolvers.core import common as c


def checked(pin):
    if (not isinstance(pin, dict) or set(pin) - {'commit', 'ref'}
            or not isinstance(pin.get('commit'), str) or not re.fullmatch(r'[a-f0-9]{40}', pin['commit'])
            or (pin.get('ref') is not None and not isinstance(pin['ref'], str))):
        raise ValueError('invalid method version in batch')
    return pin


def read(run):
    path = c.contained(run, 'method.json')
    return checked(c.read_json(path)) if path.exists() else None


def verify_checkout(commit, *, clean=True):
    """Check the executing commit. Git-only code locks also require a clean tree."""
    root = c.ENGINE_ROOT
    if Path(__file__).resolve().parents[3] != root:
        raise ValueError('loaded code differs from the pinned method checkout')
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    git = ['git', '--no-optional-locks', '-C', str(root)]
    head = subprocess.run([*git, 'rev-parse', '--show-toplevel', 'HEAD'],
                          env=env, capture_output=True, text=True)
    if head.returncode or head.stdout.splitlines() != [str(root), commit]:
        raise ValueError('method version differs from the executing Git checkout')
    if not clean:
        return
    changed = subprocess.run([*git, 'status', '--porcelain', '--untracked-files=all', '--',
                              'src/anysolvers', '.agents/skills', 'modules'],
                             env=env, capture_output=True)
    if changed.returncode or changed.stdout:
        raise ValueError('pinned method checkout has changed: ' + str(root))


def existing(run, recorded=None):
    pin = read(run)
    if recorded is not None:
        checked(recorded)
        if pin is not None and pin != recorded:
            raise ValueError('method.json differs from the recorded batch version')
        pin = recorded
    commit = os.environ.get('ANYSOLVERS_METHOD_COMMIT')
    if pin is not None and commit and pin['commit'] != commit:
        raise ValueError('batch is pinned to method commit ' + pin['commit'])
    return pin


def selected(run, recorded=None):
    """Resolve under the run lock. A partial init or resume keeps its first pin."""
    pin = existing(run, recorded)
    commit = os.environ.get('ANYSOLVERS_METHOD_COMMIT')
    if not commit:
        if pin is not None:
            verify_checkout(pin['commit'], clean=False)
        return pin
    active = checked(dict(commit=commit, ref=os.environ.get('ANYSOLVERS_METHOD_REF') or None))
    configured = os.environ.get('ANYSOLVERS_ENGINE_ROOT')
    if not configured or Path(configured).resolve() != c.ENGINE_ROOT:
        raise ValueError('method version is bound to a different engine checkout')
    verify_checkout(commit, clean=False)
    return pin or active


def worker_environment(pin):
    if not pin:
        return {}
    env = {'ANYSOLVERS_METHOD_COMMIT': pin['commit']}
    if pin.get('ref'):
        env['ANYSOLVERS_METHOD_REF'] = pin['ref']
    if home := os.environ.get('ANYSOLVERS_METHOD_HOME'):
        env['ANYSOLVERS_METHOD_HOME'] = str(Path(home).expanduser().resolve())
    return env
