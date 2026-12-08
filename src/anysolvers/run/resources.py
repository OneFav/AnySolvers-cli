"""Estimate a batch's evaluation limits from its protocol and dataset sizes."""
from anysolvers.core import common as c
from anysolvers.benchmark import resources as dataset_resources
from anysolvers.evaluation import measurements as evaluation
from anysolvers.core.module_runtime import invoke


def add_arguments(parser):
    parser.add_argument('--observed-wall-s', type=float)
    parser.add_argument('--observed-cpu-s', type=float)
    parser.add_argument('--observed-memory-mb', type=float)
    parser.add_argument('--measurement-note', help='Source and scope of public baseline measurements')


def measurements(args):
    values = {key: value for key, value in {
        'wall_s': args.observed_wall_s, 'cpu_s': args.observed_cpu_s,
        'peak_memory_mb': args.observed_memory_mb}.items() if value is not None}
    if values or args.measurement_note:
        values['note'] = args.measurement_note
    return values or None


def estimate(cfg, records, root_for, measured=None):
    anchors = [r for r in records.values() if r['manifest']['purpose'] == 'anchor']
    if len(anchors) != 1:
        raise ValueError('register the development anchor before resource planning')
    anchor = anchors[0]
    environment = anchor.get('compact_environment')
    if environment is None:
        environment = c.read_json(c.contained(root_for(anchor), anchor['manifest']['benchmark_file']))
    counts = {}
    for key, record in records.items():
        with c.contained(root_for(record), record['manifest']['cases_file']).open('rb') as stream:
            counts[key] = sum(1 for line in stream if line.strip())
    return invoke(cfg, 'datasets', dataset_resources.recommend_compute, environment['protocol'], counts,
                  cfg['compute'], invoke(cfg, 'evaluation', evaluation.resource_contract), measured)
