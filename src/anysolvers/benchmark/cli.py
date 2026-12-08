"""Create or validate a benchmark independently of a research run."""
import argparse
import json
import os
from pathlib import Path

from anysolvers.benchmark import benchmark
from anysolvers.core.cli_output import error_message


def _check(reference, validate, local_python):
    path = Path(reference).expanduser()
    if not os.environ.get('ANYSOLVERS_PROJECT_ROOT') and path.exists():
        path = path.absolute()
    return benchmark.check(path, validate=validate, local_python=local_python)


def main(argv=None, *, prog=None):
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    init = commands.add_parser('init', help='Create data/, know/ and env/ under benchmarks/NAME')
    init.add_argument('name')
    check = commands.add_parser('check', help='Check required problem, data, baseline and evaluator files')
    check.add_argument('benchmark', help='name under benchmarks/, package directory, or legacy benchmark.yaml')
    check.add_argument('--validate', action='store_true', help='Run the evaluator on dataset inputs and rule fixtures')
    check.add_argument('--python', metavar='PATH', help='Task Python interpreter for --validate')
    args = parser.parse_args(argv)
    try:
        if args.action == 'init':
            result = benchmark.create(args.name)
        else:
            if args.python and not args.validate:
                parser.error('--python requires --validate')
            result = _check(args.benchmark, args.validate, args.python)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except (ValueError, OSError) as exc:
        parser.exit(2, f'{exc}\n')
    except Exception as exc:
        parser.exit(2, f'{error_message(exc)}\n')


if __name__ == '__main__':
    main()
