"""Evaluate a command in a researcher's task environment on development cases."""
import argparse
import json
import os
from pathlib import Path


def _bindings(run, session):
    cwd = Path.cwd()
    run = run or os.environ.get('ANYSOLVERS_RUN')
    session = session or os.environ.get('ANYSOLVERS_SESSION')
    for directory in (cwd, *cwd.parents):
        if directory.parent.name != 'drafts' or directory.parent.parent.name != 'research':
            continue
        batch = directory.parents[2]
        if batch.parent.parent.name != 'runs' or not (batch / 'state.json').is_file() or not (batch / 'run.yaml').is_file():
            continue
        expected = batch.parent.name + '/' + batch.name
        project = batch.parent.parent.parent
        configured = os.environ.get('ANYSOLVERS_PROJECT_ROOT')
        if ((run and run != expected) or (session and session != directory.name)
                or (configured and Path(configured).expanduser().resolve() != project)):
            raise ValueError('working directory differs from the bound project, run or session')
        os.environ['ANYSOLVERS_PROJECT_ROOT'] = str(project)
        return expected, directory.name
    if not run or not session:
        raise ValueError('run anysolv eva in the active researcher draft directory, or bind ANYSOLVERS_RUN and ANYSOLVERS_SESSION')
    return run, session


def measurement_summary(record):
    payload = record['payload']
    result = payload['evaluation']
    if result is None:
        return {k: payload[k] for k in ('request_id', 'status', 'error')}
    reply = {key: result[key] for key in ('evaluation_id', 'candidate_id', 'dataset_id',
                                          'status', 'valid_cases', 'total_cases', 'score',
                                          'infrastructure_error', 'cleanup_confirmed')}
    reply.update(request_id=payload['request_id'], summary_file=payload['summary_file'])
    if 'budget_notice' in payload:
        reply['budget_notice'] = payload['budget_notice']
    return reply


def main(argv=None, *, prog=None):
    parser = argparse.ArgumentParser(prog=prog or 'anysolv eva', description=__doc__,
                                     usage='%(prog)s [options] FILE.py [args ...] | %(prog)s [options] -- COMMAND [args ...]')
    parser.add_argument('--dataset', help='Development dataset ID (default: the anchor dataset)')
    parser.add_argument('--parent', help='Candidate this program builds on')
    parser.add_argument('--id', help='Override the request ID derived from the program, files and dataset')
    parser.add_argument('--probe', action='store_true', help='Use this batch’s probe budget')
    parser.add_argument('--run', help='Numbered run, normally inferred from the workspace')
    parser.add_argument('--session', help='Researcher session, normally inferred from the workspace')
    parser.add_argument('command', nargs=argparse.REMAINDER, help='Any script.py or command with arguments')
    args = parser.parse_args(argv)
    command = args.command
    explicit = command[:1] == ['--']
    if explicit:
        command = command[1:]
    if not command:
        parser.error('supply a Python file or a command to run')
    run, session = args.run, args.session
    try:
        run, session = _bindings(run, session)
        # Project discovery must precede importing anysolvers.core.common, which binds the project root.
        from anysolvers.research.session import command as dispatch
        record = dispatch(run, 'program', session_id=session, argv=command, shorthand=not explicit,
                          dataset_id=args.dataset, request_id=args.id, parent=args.parent, probe=args.probe)
        reply = measurement_summary(record)
    except Exception as exc:
        from anysolvers.core.cli_output import error_message
        parser.exit(2, error_message(exc, run_id=run, session_id=session) + '\n')
    print(json.dumps(reply, ensure_ascii=False, allow_nan=False, separators=(',', ':')))
