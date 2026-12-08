"""Session commands for the research method bound to this batch. Paths to draft files are batch-relative."""
import argparse
import json
import os

from anysolvers.core import common as c
from anysolvers.core.module_runtime import invoke
from anysolvers.evaluation.cli import measurement_summary


def command(run_id, operation, **kwargs):
    from anysolvers.research import client, runtime
    _, cfg, _ = c.load_run(run_id)
    handler = runtime.exchange if operation in ('request', 'process', 'notebook') else client.direct
    return invoke(cfg, 'research', handler, run_id, operation, **kwargs)


def _binding(parser, positional=True):
    if positional:
        parser.add_argument('run', nargs='?', default=os.getenv('ANYSOLVERS_RUN'),
                            help='Batch, defaults to ANYSOLVERS_RUN')
    else:
        parser.add_argument('--run', default=os.getenv('ANYSOLVERS_RUN'),
                            help='Batch, defaults to ANYSOLVERS_RUN')
    parser.add_argument('--session', default=os.getenv('ANYSOLVERS_SESSION'),
                        help='Researcher session, defaults to ANYSOLVERS_SESSION')


def add_actions(actions):
    context = actions.add_parser('context', help='Get paths to visible development files and budget')
    _binding(context)
    context.add_argument('--wiki-query', help='Include matching excerpts from the domain wiki')
    context.add_argument('--details', action='store_true', help='Include full development context')

    evaluate = actions.add_parser('evaluate', help='Freeze a candidate and measure it on development data')
    _binding(evaluate)
    source = evaluate.add_mutually_exclusive_group(required=True)
    source.add_argument('--source', help='Editable .py under research/drafts/SESSION; request ID names the snapshot')
    source.add_argument('--manifest', dest='relative', help='Prepared candidate manifest, relative to batch')
    evaluate.add_argument('--parent', help='Parent candidate for --source; register cross-actor reuse first')
    evaluate.add_argument('--id', dest='request_id', required=True, help='Unique request ID, at most 54 characters')
    evaluate.add_argument('--dataset', dest='dataset_id', required=True, help='Development dataset ID')
    evaluate.add_argument('--evaluation', dest='evaluation_id', help='Evaluation ID, defaults to REQUEST-eval')
    evaluate.add_argument('--probe', action='store_true', help='Use this batch’s probe budget')

    result = actions.add_parser('result', help='Read a visible evaluation or check your pending request')
    _binding(result)
    key = result.add_mutually_exclusive_group(required=True)
    key.add_argument('--id', dest='request_id', help='Your research request ID')
    key.add_argument('--evaluation', dest='evaluation_id', help='Visible evaluation ID')
    result.add_argument('--details', action='store_true')
    result.add_argument('--case', dest='case_id', help='Read one case from the evaluation')

    findings = actions.add_parser('findings', help='List shared findings or read a specific finding')
    _binding(findings)
    findings.add_argument('--id', dest='request_id', help='Finding ID')

    record = actions.add_parser('record', help='Register a checkpoint, iteration, share or reuse draft')
    record.add_argument('kind', choices=('checkpoint', 'iteration', 'share', 'reuse'))
    record.add_argument('relative', metavar='FILE', help='Draft path relative to batch')
    _binding(record, positional=False)
    checkpoint = actions.add_parser('checkpoint', help='Register a checkpoint from a draft file')
    checkpoint.set_defaults(operation='record', kind='checkpoint')
    checkpoint.add_argument('relative', metavar='FILE', help='Draft path relative to batch')
    _binding(checkpoint, positional=False)
    audit = actions.add_parser('audit', help='Coordinator: verify exchange integrity and pending requests')
    _binding(audit)


def _parser(prog):
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    add_actions(parser.add_subparsers(dest='operation', required=True))
    return parser


def main(argv=None, *, prog=None):
    parser = _parser(prog or 'anysolv research')
    execute(parser.parse_args(argv), parser)


def execute(namespace, parser):
    args = vars(namespace).copy()
    run = args.pop('run')
    sid = args.pop('session')
    op = args.pop('operation')
    if not run or (op != 'audit' and not sid):
        parser.error('bind ANYSOLVERS_RUN and ANYSOLVERS_SESSION or supply batch and --session')
    if op == 'evaluate' and args.get('parent') and not args.get('source'):
        parser.error('--parent requires --source (manifests declare their own parent_id)')
    try:
        if op == 'context':
            op = 'context' if args.pop('details') else 'workspace'
        if op == 'record':
            op = args.pop('kind')
        if op == 'evaluate':
            args['quiet_replay'] = True
        value = command(run, op, session_id=sid, **args)
        if op == 'evaluate':
            value = measurement_summary(value)
        elif op in ('share', 'reuse', 'checkpoint'):
            record = value
            value = dict(id=record['record_id'], kind=record['kind'],
                         path='research/exchange/' + record['kind'] + '/' + record['record_id'] + '.json')
            if op == 'reuse':
                value['candidate'] = record['payload']['candidate']
    except Exception as exc:
        from anysolvers.core.cli_output import error_message
        parser.exit(2, error_message(exc, run_id=run, session_id=sid) + '\n')
    print(json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')))
