"""Import framework code and method packages from this checkout in source-only tests."""
from pathlib import Path
import shutil
import sys

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PACKAGE_ROOT / 'src'), str(PACKAGE_ROOT)]


def copy_legacy_engine(root):
    """Create a disposable historical checkout with its original project-relative config path."""
    for name in ('src', '.agents/skills'):
        shutil.copytree(PACKAGE_ROOT / name, root / name, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    (root / 'configs').mkdir()
    shutil.copy2(PACKAGE_ROOT / 'tests/fixtures/smoke.yaml', root / 'configs/smoke.yaml')
