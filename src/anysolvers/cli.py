"""Dispatch to a checkout's CLI modules. Each family owns its arguments and help."""
import argparse
import json
from importlib import import_module
from pathlib import Path
import sys

if __package__ in (None, ''):
    source = Path(__file__).resolve().parents[1]
    # Import the package and its method handlers from this exact checkout.
    sys.path[:0] = [str(source), str(source.parent)]

REGISTRY = Path(__file__).with_name('commands.json')


def read_commands():
    with REGISTRY.open(encoding='utf-8') as stream:
        commands = json.load(stream)
    if not isinstance(commands, dict):
        raise ValueError('expected a command mapping')
    for name, entry in commands.items():
        if not isinstance(entry, dict) or not all(isinstance(entry.get(key), str) and entry[key]
                                                  for key in ('module', 'help')):
            raise ValueError(f'{name}: expected module and help strings')
    return commands


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog='anysolv', description=__doc__)
    try:
        commands = read_commands()
    except (ValueError, OSError) as exc:
        parser.exit(2, f'{REGISTRY}: {exc}\n')
    groups = parser.add_subparsers(dest='family', required=True, metavar='COMMAND')
    for name, entry in commands.items():
        options = {} if entry.get('hidden') else {'help': entry['help']}
        groups.add_parser(name, add_help=False, **options)
    family = parser.parse_args(args[:1]).family
    module = commands[family]['module']
    try:
        entrypoint = import_module(module).main
    except (ImportError, AttributeError) as exc:
        parser.exit(2, f'anysolv {family}: unable to load {module}.main: {exc}\n')
    try:
        return entrypoint(args[1:], prog=f'anysolv {family}')
    except Exception as exc:
        from anysolvers.core.cli_output import error_message
        parser.exit(1, f'anysolv {family}: {error_message(exc)}\n')


if __name__ == '__main__':
    raise SystemExit(main())
