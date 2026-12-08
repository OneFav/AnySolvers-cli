"""Measure, select and deliver research results."""
import argparse
import os

from anysolvers.evaluation import measure
from anysolvers.run.cli import batch_action, execute


def main(argv=None, *, prog=None):
    parser = argparse.ArgumentParser(prog=prog or 'anysolv result', description=__doc__)
    actions = parser.add_subparsers(dest='command', required=True, metavar='ACTION')
    measurement = actions.add_parser('measure', help=measure.__doc__, description=measure.__doc__)
    measure.add_arguments(measurement)
    batch_action(actions, 'recommendation', 'Preview the candidate eligible for selection')
    select = batch_action(actions, 'select', 'Freeze the best eligible candidate')
    select.add_argument('--candidate', help='check this candidate against the eligible selection')
    deliver = batch_action(actions, 'deliver', 'Register an artifact from its batch-relative manifest')
    deliver.add_argument('kind')
    deliver.add_argument('manifest')
    deliver.add_argument('--module', '--plugin', dest='module', help=argparse.SUPPRESS)
    reconcile = batch_action(actions, 'reconcile', 'Recover an existing evaluation receipt',
                             command='reconcile-evaluation')
    reconcile.add_argument('--evaluation', required=True)
    retry = batch_action(actions, 'retry', 'Resume an interrupted evaluation under its original ID',
                         command='retry-evaluation')
    retry.add_argument('--evaluation', required=True)
    retry.add_argument('--remote-stopped', action='store_true')
    batch_action(actions, 'method-reports', 'List completed sessions and available method reports')
    for name, description in [('method-report-context', 'Read a session’s method evidence'),
                              ('method-report-submit', 'Attach a method description')]:
        report = batch_action(actions, name, description)
        report.add_argument('--session', default=os.environ.get('ANYSOLVERS_SESSION'))
        if name == 'method-report-submit':
            report.add_argument('--manifest', required=True)
    args = parser.parse_args(argv)
    if args.command == 'measure':
        return measure.execute(args, measurement)
    return execute(args, parser)
