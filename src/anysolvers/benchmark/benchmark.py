"""Read a portable benchmark package and verify its problem, rules and datasets."""
from anysolvers.benchmark import compact, layout
from anysolvers.benchmark.layout import INDEX, create
from anysolvers.core import common as c


def index_path(reference):
    """Canonical run reference: a package directory or an existing v1 index."""
    root = layout.package_root(reference)
    index = c.contained(root, INDEX)
    return index if index.is_file() else root


def load(path, *, validate=False, local_python=None):
    """Read the package without running its code, or also exercise its rules on request."""
    location = index_path(path)
    if location.is_dir():
        return location, compact.load(location, validate=validate, local_python=local_python)
    from anysolvers.legacy import indexed
    return indexed.load(location, validate=validate, local_python=local_python)


def reference(root, manifest):
    if 'compact_reference' in manifest:
        return manifest['compact_reference']
    from anysolvers.legacy import indexed
    return indexed.reference(root, manifest)


def check(path, *, validate=False, local_python=None):
    path = layout.project_relative(path)
    external = path.is_absolute()
    root = path if external else layout.package_root(path)
    if (root / INDEX).is_file() or root.name == INDEX:
        if external:
            raise ValueError('checking a legacy index requires ANYSOLVERS_PROJECT_ROOT set to its project')
        root, manifest = load(path, validate=True, local_python=local_python)
    elif validate:
        manifest = compact.load(root, validate=True, local_python=local_python)
    else:
        return layout.check(root)
    return {'ok': True, 'benchmark': reference(root, manifest), 'task_id': manifest['task']['task_id'],
            **({'required': list(layout.REQUIRED)} if 'compact_reference' in manifest else {}),
            'datasets': {key: entry['manifest']['purpose']
                         for key, entry in manifest['deliveries']['dataset'].items()}}
