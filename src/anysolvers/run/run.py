"""Initialize, check and record work; never launches an agent or a research loop."""
import copy
import datetime as dt
import fcntl
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from anysolvers.benchmark import benchmark as packages
from anysolvers.benchmark import compact, datasets, layout, revisions
from anysolvers.core import builtins, common as c
from anysolvers.core.common import (ROOT, contained, digest, event, file_ref, identifier, load_run,
    mutation, read_pinned, read_json, read_yaml, run_path, safe_boundary,
    save_state, sha, utc, validate)
from anysolvers.core.execution import resolve, template, validate_execution
from anysolvers.core.module_runtime import compatible, invoke, output_schema, read_module, resolve_bindings
from anysolvers.evaluation import measurements as evaluation
from anysolvers.evaluation.local import configured_python
from anysolvers.research import runtime as research_impl
from anysolvers.results import holdout, iterations, reports
from anysolvers.run import method_pin, scorer_revisions
from anysolvers.run.cli import main
from anysolvers.run.configuration import effective, overlay, read_base
from anysolvers.run.state import accept_configuration


def _settings_file(config_path, plan):
    if plan is not None:
        if config_path is not None:
            raise ValueError('choose either --plan or --config')
        relative = (Path('plans') / (plan + '.yaml')
                    if '/' not in plan and plan not in ('', '.', '..') and not Path(plan).suffix
                    else Path(plan))
        path = contained(c.ROOT, relative)
    else:
        relative = Path(config_path)
        path = c.workspace_file(relative)
    # Installed engines also supply this example to projects without a local copy.
    example = Path('examples/autoresearch.yaml')
    if not path.exists() and (relative == example or (plan is None and relative == Path('configs/autoresearch.yaml'))):
        return contained(c.ENGINE_ROOT, example)
    return path


def init(reference, config_path=None, researchers=None, rounds=None, new_batch=False, benchmark=None, *, plan=None):
    c.run_identifier(reference)
    study_id = reference.split('/')[0]
    directory = run_path(study_id)
    if (directory/'run.yaml').exists():
        raise ValueError('historical run is read-only; choose a study name')
    if new_batch and '/' in reference:
        raise ValueError('--new-batch takes a study name')
    profile = None
    if config_path is not None or plan is not None:
        profile = read_yaml(_settings_file(config_path, plan))
        if not isinstance(profile, dict):
            raise ValueError('expected research settings in a YAML mapping')
        if plan is not None:
            if profile.get('schema_version') != 9 or 'researchers' not in profile:
                raise ValueError('a plan requires schema_version 9 and a researchers roster. '
                                 'Use --config with older settings.')
            if 'modules' in profile:
                raise ValueError('a plan uses dataset_strategy for dataset selection. '
                                 'Use a method version for custom logic or --config for legacy module bindings.')
    flags = {key: value for key, value in [('researchers', researchers), ('rounds_per_researcher', rounds)]
             if value is not None}
    if not directory.exists():
        if not (benchmark or (profile or {}).get('benchmark')):
            raise ValueError('supply a benchmark in --plan or with --benchmark, or prepare a numbered run.yaml')
        document = _benchmark_document(None, profile, benchmark, flags, compact_only=plan is not None)
        run_id = reference if '/' in reference else study_id + '/001'
        directory.parent.mkdir(parents=True, exist_ok=True)
        # Publish the snapshot, batch and method pin together after all checks pass.
        with TemporaryDirectory(dir=directory.parent, prefix='.study-') as staging:
            staged_study = Path(staging) / study_id
            staged_study.mkdir()
            result = _init_benchmark(run_id, document, staged_study / run_id.split('/')[1])
            with c.directory_lock(directory.parent):
                if directory.exists():
                    raise ValueError('study created during initialization; retry: ' + study_id)
                staged_study.rename(directory)
                c.sync_directory(directory.parent)
        return result
    with c.directory_lock(directory):
        if '/' in reference:
            run_id = reference
        else:
            numbers = sorted(int(p.name) for p in directory.iterdir()
                             if p.name.isascii() and p.name.isdigit())
            initialized = [n for n in numbers if
                           (contained(directory, format(n, '03d'))/'state.json').is_file()]
            number = initialized[-1] if initialized and not new_batch else max(numbers, default=0) + 1
            run_id = f'{study_id}/{number:03d}'
        run = run_path(run_id)
        path = contained(run, 'run.yaml')
        draft = read_yaml(path) if path.is_file() else None
        if path.is_file() and not isinstance(draft, dict):
            raise ValueError('expected a YAML mapping in run.yaml')
        is_benchmark = (benchmark is not None or (draft or {}).get('schema_version') == 9
                        or (profile or {}).get('schema_version') == 9)
        if is_benchmark:
            document = _benchmark_document(draft, profile, benchmark, flags, compact_only=plan is not None)
            if not (run/'state.json').exists():
                return _init_benchmark(run_id, document, run)
            if draft != document:
                raise ValueError('edit this batch run.yaml and resume, or request --new-batch')
        else:
            from anysolvers.legacy.batches import init_study_batch
            created = init_study_batch(run_id, run, draft, config_path, flags)
            if created is not None:
                return created
    return resume(run_id)


def _apply_budget_flags(document, flags):
    roster = document.get('researchers')
    if roster is None:
        document['budgets'].update(flags)
        return
    if 'rounds_per_researcher' in flags:
        for member in roster.values():
            member['rounds'] = flags['rounds_per_researcher']
    count = flags.get('researchers', len(roster))
    if count == len(roster):
        return
    if count < len(roster):
        raise ValueError('edit the named researchers in run.yaml to remove specific actors')
    prototype = next(iter(roster.values()))
    if any(member != prototype for member in roster.values()):
        raise ValueError('add named researchers to run.yaml for a team with different settings')
    index = 1
    while len(roster) < count:
        roster.setdefault(f'r{index}', copy.deepcopy(prototype))
        index += 1


def _benchmark_document(draft, profile, benchmark, flags, *, compact_only):
    from anysolvers.benchmark.benchmark import index_path
    if profile is not None:
        validate('research_settings', profile)
    raw = profile if profile is not None else draft
    if raw is None:
        raise ValueError('specify --plan or --config, or prepare a numbered run.yaml with research settings')
    document = copy.deepcopy(raw)
    configured = document.get('benchmark') or (draft or {}).get('benchmark')
    if configured:
        document['benchmark'] = str(index_path(configured).relative_to(c.ROOT))
    if benchmark is not None:
        benchmark = str(index_path(benchmark).relative_to(c.ROOT))
        if document.get('benchmark', benchmark) != benchmark:
            raise ValueError('benchmark differs from the configured reference')
        document['benchmark'] = benchmark
    validate('benchmark_run_document', document)
    if compact_only and Path(document['benchmark']).name == layout.INDEX:
        raise ValueError('a plan requires a compact benchmark. Use --config with an indexed benchmark.yaml.')
    _apply_budget_flags(document, flags)
    if flags:
        validate('benchmark_run_document', document)
    if draft is not None and profile is not None:
        from_draft = copy.deepcopy(draft)
        validate('benchmark_run_document', from_draft)
        from_draft['benchmark'] = str(index_path(from_draft['benchmark']).relative_to(c.ROOT))
        _apply_budget_flags(from_draft, flags)
        if from_draft != document:
            raise ValueError('settings differ from existing run.yaml; edit this batch or request --new-batch')
    return document


def _init_benchmark(run_id, document, run):
    reference = document['benchmark']
    origin = c.ROOT if reference == '.' else contained(c.ROOT, reference)
    python = configured_python(document)
    snapshot = None
    if origin.is_dir():
        working = layout.files(origin)
        root, shared = revisions.freeze(run, origin, working)
        published = run_path(run_id).parent / root.relative_to(run.parent)
        manifest = compact.load(root, validate=True, local_python=python, published_root=published)
        snapshot = scorer_revisions.snapshot_state(published, working)
    else:
        if origin.name != layout.INDEX or not origin.is_file():
            raise ValueError('expected a benchmark directory or index: ' + str(origin))
        root, manifest = packages.load(document['benchmark'], validate=True, local_python=python)
        shared = packages.reference(root, manifest)
    return _init(run_id, document, None, root, manifest, shared, snapshot, directory=run)


def _init(run_id, document, base, initialization, manifest, shared_ref, extra=None, *, method=None, directory=None):
    run = directory if directory is not None else run_path(run_id)
    document_path = contained(run, 'run.yaml')
    if run.exists():
        # A crash may leave empty output directories before state.json is committed.
        if any(p.is_symlink() or (not p.is_dir() and p not in (document_path, run/'method.json'))
               for p in run.rglob('*')):
            raise ValueError('uninitialized batch already contains files; check its original state')
    method = method_pin.selected(run, method)
    cfg, lock = _configuration(run_id, document, base, initialization, manifest, shared_ref, utc(), method)
    run.mkdir(exist_ok=True)
    c.sync_directory(run.parent)
    if not document_path.exists() or read_yaml(document_path) != document:
        c.atomic_write(document_path, yaml.safe_dump(document, allow_unicode=True, sort_keys=False).encode())
    for relative in ('research/candidates','research/evaluations','research/selections',
                     'research/datasets','research/ideas','final','visualization'):
        contained(run,relative).mkdir(parents=True,exist_ok=True)
    state = {'schema_version':2,'created_at':cfg['created_at'],
             'sessions':[], 'deliveries':{k:{} for k in ('dataset','candidate','ideas','figure','report','iteration')},
             'evaluations':{},'selection':None, **(extra or {})}
    accept_configuration(state, document, cfg, lock)
    if method:
        c.write_json(contained(run, 'method.json'), method)
        state['method'] = method
    save_state(run,state)
    source = 'benchmark' if 'benchmark' in cfg else 'initialization'
    event(run, 'initialized', config_sha=state['config_sha'], **{source + '_sha':shared_ref['sha']})
    return {'run_id':run_id, 'config':str((run_path(run_id)/'run.yaml').relative_to(ROOT)), source:shared_ref,
            **({'method': method} if method else {})}


def _configuration(run_id, document, base, initialization, manifest, shared_ref, created_at, method=None):
    cfg = overlay(document, base)
    git_backed = bool(method and 'compact_reference' in manifest and 'researchers' in document
                      and not document.get('modules')
                      and all(binding['use'] in builtins.METHODS for binding in cfg['modules'].values()))
    if git_backed:
        method_pin.verify_checkout(method['commit'])
        cfg['method_commit'] = method['commit']
    cfg['modules'] = resolve_bindings(cfg['modules'], git_backed=git_backed)
    validate_execution(cfg)
    for slot, owner in manifest['modules'].items():
        compatible(owner, cfg['modules'][slot])
    cfg['task'] = copy.deepcopy(manifest['task'])
    source = 'benchmark' if document['schema_version'] == 9 else 'initialization'
    cfg[source] = shared_ref
    for record in manifest['deliveries']['dataset'].values():
        data = contained(initialization, record['manifest']['cases_file']).read_text()
        cap = cfg['budgets']['max_cases_per_dataset']
        if cap is not None and sum(bool(line.strip()) for line in data.splitlines()) > cap:
            raise ValueError('shared dataset exceeds batch case budget')
    if cfg['final']['authorized'] and not any(r['manifest']['purpose']=='final'
                                             for r in manifest['deliveries']['dataset'].values()):
        raise ValueError('authorized final evaluation requires a shared final dataset')
    cfg.update(run_id=run_id, created_at=created_at)
    from anysolvers.legacy.extensions import working_pins
    cfg['_pins'] = {} if git_backed else working_pins(cfg['modules'])
    cfg['implementation_sha'] = c.implementation_digest(cfg)
    validate('config', cfg)
    lock = {key:copy.deepcopy(cfg[key]) for key in ('run_id','created_at','task','modules','_pins',source,'implementation_sha')}
    if git_backed:
        lock['method_commit'] = method['commit']
    lock['document_sha'] = digest(document)
    if source == 'initialization':
        lock['base'] = file_ref(contained(ROOT,document['extends']))
        if read_base(document['extends']) != base:
            raise ValueError('base configuration changed during initialization')
        read_pinned(shared_ref, 'shared initialization manifest')
    if effective(document,lock) != cfg:
        raise ValueError('resolved configuration mismatch')
    return cfg, lock


def resume(run_id, scorer=None, scorer_change='auto'):
    """Adopt repaired working files while preserving this batch's inputs and history."""
    require_mutable(run_id)
    run = run_path(run_id)
    if scorer_change not in ('auto', 'minor', 'major'):
        raise ValueError('unknown scorer change classification')
    with mutation(run):
        state = read_json(run/'state.json')
        method = method_pin.selected(run, state.get('method'))
        old = state['configuration']
        document = read_yaml(run/'run.yaml')
        if 'method_commit' in old:
            if not method or method['commit'] != old['method_commit']:
                raise ValueError('configuration differs from the pinned method commit')
            if document.get('modules') or 'researchers' not in document:
                raise ValueError('a Git-pinned batch requires a researchers roster and built-in strategies. '
                                 'Use a method version to change its implementation.')
            method_pin.verify_checkout(method['commit'])
        if 'benchmark' in old:
            if document.get('benchmark') != old['benchmark']['path'] or document.get('schema_version') != 9:
                raise ValueError('benchmark reference changed; initialize a new batch')
            if Path(old['benchmark']['path']).name != packages.INDEX:
                with c.directory_lock(run.parent):
                    return scorer_revisions.resume_compact(run, run_id, state, document, scorer, scorer_change)
        from anysolvers.legacy.batches import resume_legacy_batch
        return resume_legacy_batch(run, run_id, document, state, scorer, scorer_change)


def _accept_resume(run, run_id, document, state, initialization, manifest, shared, *,
                   source='benchmark', base=None, scorer=None, extra=None, change=None):
    old = state['configuration']
    method = method_pin.selected(run, state.get('method'))
    cfg, lock = _configuration(run_id, document, base, initialization, manifest, shared, old['created_at'], method)
    if cfg['modules']['datasets']['id'] != old['modules']['datasets']['id']:
        safe_boundary(state)
    roster = cfg.get('researchers')
    for session in state['sessions']:
        if session['status'] != 'active':
            continue
        if ((roster is not None and session['actor'] not in roster)
                or (roster is None and 'researcher' in session)):
            raise ValueError('end the active session before removing researcher ' + session['actor'])
    previous = state['config_sha']
    adopt_method = method is not None and (state.get('method') != method or not (run/'method.json').exists())
    save = any(state.get(k) != v for k, v in (extra or {}).items())
    state.update(extra or {})
    config_changed = accept_configuration(state, document, cfg, lock)
    if adopt_method:
        state['method'] = method
    _, _, view = load_run(run_id, proposed=state)
    if adopt_method or save or config_changed or scorer or change:
        # A live local measurement holds this shared lease until its state commit.
        with (run/'research/.measurement.lock').open('a+') as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('measurement in progress; resume after it settles') from None
            if scorer:
                c.repair_scorer(run, cfg, view, Path(scorer))
            if change and change['requires_rescoring']:
                stale = set(view.get('stale_evaluations', []))
                for eid, relative in view['evaluations'].items():
                    summary = read_json(contained(run, relative))
                    dataset = view['deliveries']['dataset'][summary['dataset_id']]
                    if ('compact_environment' in dataset or dataset['manifest'].get('benchmark_file') == '@anchor'):
                        if summary['status'] not in ('completed', 'failed'):
                            raise ValueError('recover the in-flight evaluation before revising its scorer: ' + eid)
                        stale.add(eid)
                view['stale_evaluations'] = sorted(stale)
                if view.get('selection'):
                    view.setdefault('selection_history', []).append(view['selection'])
                    view['selection'] = None
            if previous != state['config_sha']:
                view.setdefault('previous_configurations', []).append(previous)
                for session in view['sessions']:
                    if session['status'] == 'active':
                        session.setdefault('config_history', []).append(state['config_sha'])
            if adopt_method:
                c.write_json(contained(run, 'method.json'), method)
                view['method'] = method
            save_state(run, view)
            event(run, 'resumed', previous_config_sha=previous, config_sha=state['config_sha'],
                  scorer_overrides=view.get('scorer_overrides', {}), **({'scorer_change':change} if change else {}))
    return {'run_id':run_id, 'resumed':True, 'config':str((run/'run.yaml').relative_to(ROOT)),
            source:shared, 'stale_evaluations':sorted(view.get('stale_evaluations', [])),
            **({'scorer_change':change} if change else {}), **({'method':method} if method else {})}


def assert_time(cfg):
    elapsed=(dt.datetime.now(dt.timezone.utc)-dt.datetime.fromisoformat(cfg['created_at'])).total_seconds()
    if elapsed >= cfg['budgets']['run_wall_s']:
        raise ValueError('run admission deadline reached')


def deliver(run,cfg,state,kind,relative,slot):
    destinations = {'dataset': ('datasets', 'research/datasets', datasets.validate_delivery),
                    'ideas': ('ideas', 'research/ideas', 'validate_delivery'),
                    'candidate': ('research', 'research/candidates', research_impl.validate_delivery),
                    'iteration': ('selections', 'research/selections', iterations.validate_delivery),
                    'report': ('final', 'final', holdout.validate_delivery),
                    'figure': ('final', 'visualization', holdout.validate_delivery)}
    if kind not in destinations or kind not in state['deliveries']:
        raise ValueError('unknown delivery kind: ' + kind)
    owner, prefix, validator = destinations[kind]
    slot = slot or owner
    if kind == 'figure' and slot == 'visualization' and slot not in cfg['modules']:
        slot = 'final'
    if slot not in cfg['modules']:
        raise ValueError('unknown delivery kind or module slot')
    entry=cfg['modules'][slot]
    if kind not in entry['produces']:
        raise ValueError('module does not declare this output contract')
    def local_file(path):
        target = contained(run,path)
        if not target.is_relative_to(contained(run,prefix)):
            raise ValueError('batch '+kind+' files must be under '+prefix+'/')
        return target
    manifest_path=local_file(relative)
    data=read_json(manifest_path)
    c.validate_schema(output_schema(entry, kind), data)
    if kind=='dataset' and data['purpose']!='challenge':
        raise ValueError('anchor/final belong to shared initialization; batch data must be challenge')
    if state['selection'] and kind in ('candidate','dataset','ideas','iteration'):
        raise ValueError('research artifacts cannot be added after selection')
    files={relative:sha(manifest_path)}
    def add(path):
        p=local_file(path)
        if not p.is_file():raise ValueError('missing delivery: '+path)
        files[path]=sha(p)
        return p
    key=data.get(kind+'_id',Path(relative).stem)
    identifier(key)
    if key in state['deliveries'][kind]:
        raise ValueError('delivery ID already exists; create a new version')
    if 'validate_delivery' in entry['handlers']:
        invoke(cfg, slot, validator, run, cfg, state, data, add, entry)
    state['deliveries'][kind][key]={'manifest':data,'manifest_path':relative,'files':files,
          'module_sha':entry['sha'],'module_id':entry['id'],
          'config_sha':state['config_sha'],'delivered_at':utc()}
    save_state(run,state);event(run,'delivered',artifact_kind=kind,id=key,module_sha=entry['sha'])
    return {'kind':kind,'id':key,'checked_files':len(files)}


def select(run,cfg,state,candidate):
    return invoke(cfg,'final',holdout.select,run,cfg,state,candidate)


def _slot(args):
    return getattr(args,'module',None) or getattr(args,'plugin',None)


def require_mutable(run_id):
    if read_yaml(run_path(run_id)/'run.yaml').get('schema_version') not in (8, 9):
        raise ValueError('historical run is read-only; initialize a new run')


def inspect(args):
    run,cfg,state=load_run(args.run,read_only=True)
    from anysolvers.legacy import historical as history
    historical = history.read_only(read_yaml(run/'run.yaml'))
    if args.command=='config':return cfg
    if args.command=='check':
        if not historical:
            invoke(cfg, 'research', research_impl.audit, run, cfg, state)
        return {'ok':True,'config_sha':state['config_sha'],
                'sealed_artifacts':sum(map(len,state['deliveries'].values())),
                'implementation_sha':cfg.get('implementation_sha'),
                'historical_read_only':historical,
                'working_file_changes':history.working_file_changes(cfg) if historical else []}
    if args.command in ('module','plugin'):
        entry=cfg.get('modules',cfg.get('plugins',{}))[args.slot]
        return {'slot':args.slot,'sha':entry['sha'],
                'text':read_pinned(entry,'module file').decode(),
                'execution':resolve(cfg,args.slot) if not historical else None,
                'historical_read_only':historical}
    selection = state['selection']
    if selection and selection.get('evaluation_id') in state.get('stale_evaluations', []):
        selection = dict(selection, frozen_score=selection['score'], score=None, requires_rescoring=True)
    elif selection and selection.get('evaluation_id') in state.get('evaluation_history', {}):
        current = read_json(contained(run, state['evaluations'][selection['evaluation_id']]))
        selection = dict(selection, frozen_score=selection['score'], score=current.get('score'))
    return {'run_id':args.run,'sessions':state['sessions'],
            'artifacts':{k:list(v) for k,v in state['deliveries'].items()},
            'evaluations':len(state['evaluations']),'selection':selection,
            'budgets':cfg['budgets'], 'stale_evaluations':state.get('stale_evaluations', []),
            'historical_read_only':historical}


def command(args):
    if args.command.startswith('study-'):
        from anysolvers.legacy.study_cli import command as study_command
        return study_command(args.command.removeprefix('study-'), args)
    if args.command=='launch-spec':
        actor = getattr(args, 'actor', None)
        role = args.role or ('researcher' if actor else 'self')
        if args.config:
            return resolve(template(args.config), _slot(args), role, actor=actor)
        require_mutable(args.run)
        with mutation(run_path(args.run)):
            _,cfg,_=load_run(args.run)
            assert_time(cfg)
            return resolve(cfg, _slot(args), role, actor=actor)
    if args.command == 'init':
        return init(args.run, getattr(args, 'config', None), getattr(args, 'researchers', None),
                    getattr(args, 'rounds', None), getattr(args, 'new_batch', False),
                    getattr(args, 'benchmark', None), plan=getattr(args, 'plan', None))
    if args.command == 'resume':return resume(args.run, getattr(args, 'scorer', None), getattr(args, 'scorer_change', 'auto'))
    if args.command == 'retry-evaluation':
        _, cfg, _ = load_run(args.run)
        return invoke(cfg, 'evaluation', evaluation.retry, args.run, args.evaluation, getattr(args, 'remote_stopped', False))
    if args.command == 'resources':
        from anysolvers.run.resources import estimate, measurements
        run, cfg, state = load_run(args.run)
        result = estimate(cfg, state['deliveries']['dataset'],
                          lambda record: c.delivery_root(run, record), measurements(args))
        return dict(run_id=args.run, **result)
    if args.command == 'reconcile-evaluation':
        require_mutable(args.run)
        _, cfg, _ = load_run(args.run)
        return invoke(cfg, 'evaluation', evaluation.reconcile, args.run, args.evaluation)
    if args.command in ('config','check','status','module','plugin'):
        return inspect(args)
    require_mutable(args.run)
    run=run_path(args.run)
    with mutation(run):
        run,cfg,state=load_run(args.run,replacing_slot=args.slot if args.command=='bind' else None)
        if args.command=='bind':
            safe_boundary(state);assert_time(cfg)
            if args.slot not in cfg['modules']:raise ValueError('unknown slot')
            if args.slot=='task':
                raise ValueError('task belongs to shared initialization; use a new study')
            document=read_yaml(run/'run.yaml')
            base=read_base(document['extends']) if 'extends' in document else None
            merged=overlay(document,base)
            params=merged['modules'][args.slot].get('params',{})
            strategy = args.slot == 'datasets' and args.path in ('stratified-holdout', 'feedback-challenges')
            if 'method_commit' in cfg and not strategy:
                raise ValueError('use anysolv method fork to change a Git-pinned implementation')
            new=read_module(args.path,params,contracts_only='method_commit' in cfg);old=cfg['modules'][args.slot]
            compatible(old,new)
            proposed=copy.deepcopy(cfg);proposed['modules'][args.slot]=new
            validate('config',proposed);validate_execution(proposed)
            if strategy and document.get('schema_version') == 9 and not document.get('modules'):
                document['dataset_strategy'] = args.path
            else:
                document.setdefault('modules',{}).setdefault(args.slot,{})['use']=args.path
                if args.slot == 'datasets':
                    document.pop('dataset_strategy', None)
            lock=copy.deepcopy(state['configuration'])
            lock['modules'][args.slot]=new;lock['document_sha']=digest(document)
            lock['implementation_sha']=c.implementation_digest(lock)
            cfg=effective(document,lock);validate_execution(cfg)
            previous=file_ref(run/'run.yaml');previous_config_sha=state['config_sha']
            old_config=(run/'run.yaml').read_bytes();old_state=(run/'state.json').read_bytes()
            try:
                c.atomic_write(run/'run.yaml', yaml.safe_dump(document,allow_unicode=True,sort_keys=False).encode())
                accept_configuration(state, document, cfg, lock)
                save_state(run,state)
            except Exception:
                c.atomic_write(run/'run.yaml', old_config)
                c.atomic_write(run/'state.json', old_state)
                raise
            event(run,'module_bound',slot=args.slot,old=old['sha'],new=new['sha'],
                  previous_config=previous['sha'],previous_config_sha=previous_config_sha,
                  config_sha=state['config_sha'])
            return {'slot':args.slot,'module':new['id'],'sha':new['sha']}
        if args.command == 'reconcile-exchange':
            request_id = getattr(args, 'cancel_request', None)
            options = {'cancel_request': request_id} if request_id is not None else {}
            return invoke(cfg, 'research', research_impl.reconcile, run, cfg, state, **options)
        if args.command == 'recommendation':
            return invoke(cfg, 'final', holdout.recommendation, run, cfg, state)
        if args.command == 'method-reports':
            return invoke(cfg, 'selections', reports.pending_reports, run, cfg, state)
        if args.command == 'method-report-context':
            return invoke(cfg, 'selections', reports.report_context, run, cfg, state, args.session)
        if args.command == 'method-report-submit':
            return invoke(cfg, 'selections', reports.report_submit, run, cfg, state, args.session,
                          read_json(contained(run, args.manifest)))
        if args.command=='deliver':return deliver(run,cfg,state,args.kind,args.manifest,_slot(args))
        if args.command=='select':return select(run,cfg,state,getattr(args,'candidate',None))
        if args.command=='iteration-context':
            query = getattr(args, 'wiki_query', None)
            options = {'wiki_query': query} if query else {}
            return invoke(cfg,'selections',iterations.context,run,cfg,state,getattr(args,'actor',None), **options)
        actor=identifier(args.actor)
        if args.command=='begin-session':
            if _slot(args) != 'research':
                raise ValueError('anysolv research start requires the research module')
            return invoke(cfg,'research',research_impl.begin_session,run,cfg,state,actor,args.role,
                          getattr(args,'idea',None),getattr(args,'iteration',None),utc())
        if args.command=='resume-session':
            return invoke(cfg,'research',research_impl.resume_session,run,cfg,state,actor,args.native_id,args.stopped_at)
        if args.command=='activate-session':
            return invoke(cfg,'research',research_impl.activate_session,run,cfg,state,actor,args.native_id,utc())
        if args.command=='end-session':
            return invoke(cfg,'research',research_impl.end_session,run,cfg,state,actor,args.status,
                          getattr(args,'native_id',None),utc())
        raise ValueError('unknown command')
