"""Measure a baseline or frozen candidate with the evaluation method bound to a batch."""
from __future__ import annotations

import argparse
import json
import os

from anysolvers.core import common
from anysolvers.core.cli_output import error_message
from anysolvers.core.module_runtime import invoke


def evaluate(run_id, candidate_id, dataset_id, evaluation_id, probe=False, task_dir=None):
    from anysolvers.evaluation import measurements as evaluation
    _, cfg, _ = common.load_run(run_id)
    return invoke(cfg, 'evaluation', evaluation.evaluate, run_id, candidate_id, dataset_id,
                  evaluation_id, probe, task_dir)


def details(run_id, evaluation_id, case_id=None):
    from anysolvers.evaluation import measurements as evaluation
    _, cfg, _ = common.load_run(run_id)
    return invoke(cfg, 'evaluation', evaluation.details, run_id, evaluation_id, case_id)


def add_arguments(parser):
    batch = parser.add_mutually_exclusive_group()
    batch.add_argument('batch', metavar='RUN', nargs='?', help='batch ID (default: ANYSOLVERS_RUN)')
    batch.add_argument('--run', help='batch ID')
    parser.add_argument("--candidate")
    parser.add_argument("--dataset")
    parser.add_argument("--evaluation")
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--details", metavar="EVAL_ID")
    parser.add_argument("--case", metavar="CASE_ID")


def main(argv=None, *, prog=None):
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    add_arguments(parser)
    execute(parser.parse_args(argv), parser)


def execute(args, parser):
    run = args.batch or args.run or os.getenv('ANYSOLVERS_RUN')
    if not run:
        parser.error("supply a batch ID or set ANYSOLVERS_RUN")
    if args.details:
        if args.candidate or args.dataset or args.evaluation or args.probe:
            parser.error("--details cannot execute a measurement")
    elif not all((args.candidate, args.dataset, args.evaluation)) or args.case:
        parser.error("measurements require --candidate, --dataset, --evaluation; --case requires --details")
    try:
        result = details(run, args.details, args.case) if args.details else evaluate(
            run, args.candidate, args.dataset, args.evaluation, args.probe)
        if not args.details and 'details_file' in result:
            fields = ('evaluation_id', 'candidate_id', 'dataset_id', 'status', 'score',
                      'all_valid', 'valid_cases', 'completed_cases', 'total_cases', 'cached',
                      'queue_wait_s', 'wall_s', 'infrastructure_error', 'cleanup_confirmed',
                      'error', 'details_file')
            result = {key: result[key] for key in fields if key in result}
    except Exception as exc:
        parser.exit(2, f"{error_message(exc, run_id=run)}\n")
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    main()
