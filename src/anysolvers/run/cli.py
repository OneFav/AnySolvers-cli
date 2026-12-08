"""Create, configure and check a numbered research batch."""
import argparse
import json
import os
from pathlib import Path
import sys

from anysolvers.core.cli_output import error_message


def batch_action(commands, name, description, *, command=None, legacy=False):
    options = {} if legacy else {'help': description}
    sub = commands.add_parser(name, description=description, **options)
    sub.add_argument('run', nargs='?', default=os.environ.get('ANYSOLVERS_RUN'),
                     help='batch ID (defaults to ANYSOLVERS_RUN)')
    if command:
        sub.set_defaults(command=command)
    return sub


def main(argv=None, *, prog=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    action = argv[0] if argv else ''
    if action.startswith('study-'):
        from anysolvers.legacy.study_cli import main as study_main
        label = f'{prog or Path(sys.argv[0]).name} {argv[0]}'
        return study_main(argv[1:], prog=label, action=argv[0].removeprefix('study-'))
    research_aliases = {'activate-session': 'activate', 'resume-session': 'resume',
                        'end-session': 'end', 'iteration-context': 'iteration-context',
                        'reconcile-exchange': 'reconcile-exchange'}
    if action in research_aliases:
        from anysolvers.research import cli as research
        return research.main([research_aliases[action], *argv[1:]], prog='anysolv research')
    result_aliases = {'deliver': 'deliver', 'select': 'select', 'recommendation': 'recommendation',
                      'method-reports': 'method-reports', 'method-report-context': 'method-report-context',
                      'method-report-submit': 'method-report-submit', 'reconcile-evaluation': 'reconcile',
                      'retry-evaluation': 'retry'}
    if action in result_aliases:
        from anysolvers.results import cli as result
        return result.main([result_aliases[action], *argv[1:]], prog='anysolv result')

    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True, metavar='ACTION')
    default_run = os.environ.get('ANYSOLVERS_RUN')

    def batch(name, description, *, legacy=False):
        return batch_action(commands, name, description, legacy=legacy)

    init = batch('init', 'Open or create a numbered research run')
    init.add_argument('--benchmark', help='benchmark name, directory or benchmark.yaml')
    settings = init.add_mutually_exclusive_group()
    settings.add_argument('--plan', help='v9 plan with named researchers for a compact benchmark '
                                         '(name in plans/ or project-relative YAML)')
    settings.add_argument('--config', help='project-relative settings file, including legacy profiles '
                                           'and shared-study configurations')
    init.add_argument('--new-batch', action='store_true')
    init.add_argument('--researchers', type=int)
    init.add_argument('--rounds', type=int)
    resume = batch('resume', 'Adopt repaired configuration or scorer in this batch')
    resume.add_argument('--scorer')
    resume.add_argument('--scorer-change', choices=('auto', 'minor', 'major'), default='auto',
                        help='Classify a benchmark scorer revision (default: auto)')
    batch('check', 'Verify pinned inputs and audit research records')
    batch('status', 'Show budget, session, and artifact status', legacy=True)
    batch('config', 'Print the resolved batch configuration')
    from anysolvers.run.resources import add_arguments
    add_arguments(batch('resources', 'Estimate compute limits using this batch and its datasets'))
    module = batch('module', 'Read a bound method and its execution settings', legacy=True)
    module.add_argument('slot')
    plugin = batch('plugin', 'Alias for module', legacy=True)
    plugin.add_argument('slot')
    bind = batch('bind', 'Replace a compatible method at an idle boundary', legacy=True)
    bind.add_argument('slot')
    bind.add_argument('path')

    spec = commands.add_parser('launch-spec', help='Resolve native launch options')
    source = spec.add_mutually_exclusive_group()
    source.add_argument('--config')
    source.add_argument('--run', default=default_run)
    spec.add_argument('--module', '--plugin', dest='module', default='research', help=argparse.SUPPRESS)
    spec.add_argument('--role', help='Defaults to researcher with --actor, otherwise self')
    spec.add_argument('--actor', help='Preview the assignment for this named researcher')

    args = parser.parse_args(argv)
    if args.command == 'launch-spec' and args.config:
        args.run = None
    execute(args, parser)


def execute(args, parser):
    from anysolvers.run.run import command
    if not args.run and not (args.command == 'launch-spec' and args.config):
        parser.error('supply a batch ID or set ANYSOLVERS_RUN')
    if hasattr(args, 'session') and not args.session:
        parser.error('supply --session or set ANYSOLVERS_SESSION')
    try:
        print(json.dumps(command(args), ensure_ascii=False, allow_nan=False, separators=(',', ':')))
    except Exception as exc:
        # A numbered draft must remain retryable after a configuration error.
        parser.exit(1, f'{error_message(exc, run_id=None if args.command == "init" else args.run)}\n')


if __name__ == '__main__':
    main()
