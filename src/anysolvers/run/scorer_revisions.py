"""Adopt compact benchmark revisions and fork started batches when rules change."""
from pathlib import Path

import yaml

from anysolvers.benchmark import compact, layout, revisions
from anysolvers.core import common as c
from anysolvers.core.io import contained, digest, read_json, read_yaml
from anysolvers.evaluation.local import configured_python
from anysolvers.run import method_pin


def snapshot_state(root, working):
    return dict(benchmark_snapshot=str(root.relative_to(c.ROOT)),
                source_scorer_sha=working['env/evaluate.py'])


def resume_compact(run, run_id, state, document, scorer, mode):
    from anysolvers.run.run import _accept_resume

    previous = state['configuration']['benchmark']
    origin = layout.package_root(document['benchmark'])
    working = layout.files(origin)
    original = revisions.snapshot_path(run, previous)
    started = bool(any(s.get('activated_at') or s.get('native_id') for s in state['sessions'])
                   or state['evaluations'] or state.get('selection')
                   or any(state['deliveries'][kind] for kind in ('candidate', 'iteration', 'report', 'figure')))
    if state.get('benchmark_snapshot'):
        original, _ = revisions.load_frozen(run, state, previous)
    elif original.is_dir():
        if layout.reference(original, layout.files(original))['sha'] != previous['sha']:
            raise ValueError('stored benchmark revision is damaged')
    elif digest(working) == previous['sha']:
        revisions.freeze(run, origin, working)
    elif started:
        raise ValueError('this batch predates benchmark snapshots. Restore the original benchmark '
                         + previous['sha'] + ' at ' + previous['path']
                         + ' and resume once before applying a scorer revision')

    replacement = Path(scorer).expanduser() if scorer else None
    if replacement is None and original.is_dir() and state.get('source_scorer_sha') == working['env/evaluate.py']:
        # A previous --scorer FILE may have supplied a batch-local replacement.
        replacement = original/'env/evaluate.py'
    frozen, shared = revisions.freeze(run, origin, working, replacement, package_name=original.name)
    change = None
    if shared != previous:
        if original.is_dir():
            change = revisions.classify(original, frozen, mode)
        else:
            change = dict(classification='major', mode=mode, reason='unstarted batch predates snapshots',
                          files=[], requires_rescoring=True)
        change.update(previous_sha=previous['sha'], sha=shared['sha'])
    manifest = compact.load(frozen, validate=bool(change), local_python=configured_python(document))
    extra = snapshot_state(frozen, working)
    if change and not change['requires_rescoring']:
        old_anchor = compact.load(original)['deliveries']['dataset']['dev']
        signatures = set(state.get('equivalent_benchmark_signatures', []))
        signatures.add(compact.environment_signature(old_anchor))
        extra['equivalent_benchmark_signatures'] = sorted(signatures)
    elif change:
        extra['equivalent_benchmark_signatures'] = []
    if change and started:
        final_delivered = any(state['deliveries'][kind] for kind in ('report', 'figure'))
        final_measured = any(read_json(contained(run, p))['dataset_purpose'] == 'final'
                             for p in state['evaluations'].values())
        if change['classification'] == 'major':
            change['decision_reason'] = 'major revision of a started batch'
        elif change['requires_rescoring'] and (final_delivered or final_measured):
            change['decision_reason'] = 'sealed final outcomes or deliverables use the previous rules'
        if 'decision_reason' in change:
            return _fork_revision(run, run_id, state, document, frozen, manifest, shared, extra, change)
    return _accept_resume(run, run_id, document, state, frozen, manifest, shared,
                          extra=extra, change=change)


def _fork_revision(run, run_id, state, document, frozen, manifest, shared, extra, change):
    from anysolvers.run.run import _accept_resume, _init

    previous = state['configuration']
    accepted = c.accepted_document(run, state)
    origin = dict(run_id=run_id, previous_sha=change['previous_sha'], sha=shared['sha'])
    numbers = sorted(int(p.name) for p in run.parent.iterdir() if p.name.isascii() and p.name.isdigit())
    for n in reversed(numbers):
        child = contained(run.parent, format(n, '03d'))
        state_file = contained(child, 'state.json')
        if not state_file.is_file():
            continue
        existing = read_json(state_file)
        if existing.get('forked_from') != origin or existing['configuration']['benchmark'] != shared:
            continue
        child_id = run_id.split('/')[0] + '/' + child.name
        current = read_yaml(child/'run.yaml')
        if (existing['configuration']['document_sha'] != digest(current)
                or (document != accepted and document != current)):
            raise ValueError('a batch for this scorer already exists: ' + child_id
                             + '; configure and resume that batch directly')
        result = dict(run_id=child_id, config=str((child/'run.yaml').relative_to(c.ROOT)),
                      benchmark=shared, reused_batch=True)
        break
    else:
        child_id = run_id.split('/')[0] + '/' + format(max(numbers) + 1, '03d')
        result = _init(child_id, document, None, frozen, manifest, shared, {**extra, 'forked_from':origin},
                       method=method_pin.selected(run, state.get('method')))
    # Preserve the original inputs, even when both YAML settings and scorer were edited.
    if document != accepted:
        c.atomic_write(run/'run.yaml', yaml.safe_dump(accepted, allow_unicode=True, sort_keys=False).encode())
    original = (contained(c.ROOT, state['benchmark_snapshot']) if state.get('benchmark_snapshot')
                else revisions.snapshot_path(run, previous['benchmark']))
    # The old batch may also need its runtime pins refreshed after a checkout upgrade.
    previous_state = snapshot_state(original, layout.files(original))
    previous_state['source_scorer_sha'] = state.get('source_scorer_sha', previous_state['source_scorer_sha'])
    _accept_resume(run, run_id, accepted, state, original, compact.load(original), previous['benchmark'],
                   extra=previous_state)
    return {**result, 'resumed':False, 'forked_from':run_id, 'scorer_change':change,
            'stale_evaluations':sorted(existing.get('stale_evaluations', [])) if result.get('reused_batch') else []}
