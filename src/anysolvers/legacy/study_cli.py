"""Prepare and seal shared study inputs, and estimate resources from the registered data."""
import argparse
import json

from anysolvers.legacy import study
from anysolvers.run import resources
from anysolvers.core.cli_output import error_message


def command(action, args):
    if action == 'init':
        return study.create(args.study, args.config)
    if action == 'deliver':
        module = getattr(args, 'module', None) or getattr(args, 'plugin', None)
        return study.deliver(args.study, args.kind, args.manifest, module)
    if action == 'resume':
        return study.resume(args.study)
    if action == 'seal':
        return study.seal(args.study)
    if action == 'check':
        return study.check(args.study)
    if action == 'resources':
        return study.plan_resources(args.study, args.config, resources.measurements(args))
    raise ValueError('unknown study command: ' + action)


ACTIONS = {
    'init': 'Prepare a study and register its task',
    'deliver': 'Register datasets or initial ideas',
    'resume': 'Verify and continue a draft from a previous checkout',
    'seal': 'Freeze shared inputs for numbered batches',
    'check': 'Verify the shared initialization',
    'resources': 'Estimate compute limits and slots from the prepared data',
}


def _arguments(parser, action):
    parser.add_argument('study', help='study name')
    if action in ('init', 'resources'):
        parser.add_argument('--config', required=True)
    if action == 'deliver':
        parser.add_argument('kind', choices=['dataset', 'ideas'])
        parser.add_argument('manifest')
        parser.add_argument('--module', help='defaults to the owner of the artifact kind')
    if action == 'resources':
        resources.add_arguments(parser)


def main(argv=None, *, prog=None, action=None):
    parser = argparse.ArgumentParser(prog=prog, description=ACTIONS.get(action, __doc__))
    if action is None:
        commands = parser.add_subparsers(dest='command', required=True)
        for name, description in ACTIONS.items():
            _arguments(commands.add_parser(name, help=description), name)
    elif action in ACTIONS:
        parser.set_defaults(command=action)
        _arguments(parser, action)
    else:
        parser.error('unknown study action: ' + action)
    args = parser.parse_args(argv)
    try:
        result = command(args.command, args)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(',', ':')))
    except Exception as exc:
        parser.exit(2, f'{error_message(exc)}\n')


if __name__ == '__main__':
    main()
