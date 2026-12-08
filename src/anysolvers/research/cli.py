"""Delegate a researcher, manage their session and work with development evidence."""
import argparse
import sys

from anysolvers.run.cli import batch_action, execute
from anysolvers.research import session


def main(argv=None, *, prog=None):
    parser = argparse.ArgumentParser(prog=prog or 'anysolv research', description=__doc__)
    actions = parser.add_subparsers(dest='operation', required=True, metavar='ACTION')
    start = batch_action(actions, 'start', 'Register a researcher and return native launch options',
                         command='begin-session')
    start.add_argument('--actor', required=True)
    start.add_argument('--module', '--plugin', dest='module', default='research', help=argparse.SUPPRESS)
    start.add_argument('--role', default='researcher')
    starting_point = start.add_mutually_exclusive_group(required=True)
    starting_point.add_argument('--idea')
    starting_point.add_argument('--iteration')

    activate = batch_action(actions, 'activate', 'Bind the native agent and start its research clock',
                            command='activate-session')
    activate.add_argument('--actor', required=True)
    activate.add_argument('--native-id', required=True)
    resume = batch_action(actions, 'resume', 'Bind a replacement for a stopped native agent',
                          command='resume-session')
    resume.add_argument('--actor', required=True)
    resume.add_argument('--native-id', required=True)
    resume.add_argument('--stopped-at')
    end = batch_action(actions, 'end', 'Close a stopped native session', command='end-session')
    end.add_argument('--actor', required=True)
    end.add_argument('--status', choices=('completed', 'failed'), required=True)
    end.add_argument('--native-id')

    session.add_actions(actions)
    iteration = batch_action(actions, 'iteration-context', 'Read evidence for the next iteration',
                             command='iteration-context')
    iteration.add_argument('--actor')
    iteration.add_argument('--wiki-query', help='Include relevant domain wiki excerpts')
    reconcile = batch_action(actions, 'reconcile-exchange', 'Recover research records and interrupted preflights',
                             command='reconcile-exchange')
    reconcile.add_argument('--cancel-request', metavar='ID', help='Release a pending request before execution starts')

    argv = list(sys.argv[1:] if argv is None else argv)
    # Previous releases accepted research [RUN] --actor ... without an explicit action.
    if argv and argv[0] not in actions.choices and argv[0] not in ('--help', '-h'):
        if argv[0].startswith('-') or '/' in argv[0]:
            argv.insert(0, 'start')
    args = parser.parse_args(argv)
    if hasattr(args, 'command'):
        return execute(args, parser)
    return session.execute(args, parser)
