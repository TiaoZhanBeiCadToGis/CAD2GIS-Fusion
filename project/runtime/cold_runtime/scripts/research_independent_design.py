"""Spawned JSON-only cold worker with a read allowlist and hard wall-clock cap.

This command never accepts manual-reference or historical-candidate arguments.
Evaluation/export runs separately after the frozen design is independently checked.
"""
import argparse
import json
import multiprocessing as mp
from pathlib import Path
import sys
import time

WORK = Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:
    sys.path.insert(0, str(WORK))


def _worker(dest, hard_end, seed):
    sys.dont_write_bytecode = True
    # No domain algorithm or data reader is imported before the boundary.
    from cad2gis.design.independent_io import GenerationIOGuard
    dest = Path(dest)
    with GenerationIOGuard(inputs=[dest/n for n in ['input.json', 'rules.json', 'prices.json']],
                           output=dest, code_root=WORK) as guard:
        from cad2gis.design.independent_design import generate_design
        from cad2gis.design.independent_runs import save_generated_run
        load = lambda name: json.loads((dest/name).read_text(encoding='utf-8'))
        def progress(value):
            with (dest/'progress.jsonl').open('a', encoding='utf-8') as f:
                f.write(json.dumps(value, ensure_ascii=False, allow_nan=False)+'\n')
        value, rules, prices = load('input.json'), load('rules.json'), load('prices.json')
        answer = generate_design(value, rules, prices, deadline_s=max(0., hard_end-time.monotonic()-8.),
                                 seed=seed, on_progress=progress)
        save_generated_run(dest, value, rules, prices, answer, guard.report())
        print('FROZEN' if (dest/'freeze.json').is_file() else 'FAILED_DRAFT', answer.status,
              answer.timings, flush=True)


def run(input_path, rules_path, prices_path, output, *, seconds=600., seed=17):
    if seconds <= 0:
        raise ValueError('POSITIVE_SUPERVISOR_BUDGET_REQUIRED')
    dest = Path(output); dest.mkdir(parents=True, exist_ok=False)
    # Only three sanitized JSON blobs are staged. No raw-source audit paths or
    # previous outputs are supplied to the worker.
    for source, name in [(input_path, 'input.json'), (rules_path, 'rules.json'), (prices_path, 'prices.json')]:
        dest.joinpath(name).write_bytes(Path(source).read_bytes())
    started = time.monotonic(); hard_end = started+seconds
    process = mp.get_context('spawn').Process(target=_worker, args=(str(dest), hard_end, seed))
    process.start()
    while process.is_alive() and time.monotonic() < hard_end:
        process.join(timeout=min(1., max(.01, hard_end-time.monotonic())))
    timed_out = process.is_alive()
    if timed_out:
        process.terminate(); process.join(timeout=5.)
        if process.is_alive():
            process.kill(); process.join(timeout=5.)
    receipt = dict(elapsed_s=time.monotonic()-started, hard_budget_s=seconds,
                   hard_timeout=timed_out, worker_exitcode=process.exitcode,
                   fresh_spawn=True, manual_or_history_handles_passed=False)
    (dest/'supervisor.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    print(json.dumps(receipt), flush=True)
    if timed_out or process.exitcode != 0 or not (dest/'freeze.json').is_file():
        value = json.loads((dest/'input.json').read_text(encoding='utf-8'))
        failure = dict(status='HARD_TIMEOUT' if timed_out else 'WORKER_FAILED',
                       input_digest=value['input_digest'], source_premise_ids=value['source_premise_ids'],
                       all_units=value['total_units'], outcomes={r['id']: dict(code=r['code'], units=r['units'],
                           status='ZERO_DEMAND' if r['status'] == 'ZERO_DEMAND' else 'NO_ACCEPTED_FROZEN_FULL_DESIGN')
                           for r in value['premises']}, supervisor=receipt)
        (dest/'failure.json').write_text(json.dumps(failure, ensure_ascii=False, indent=2), encoding='utf-8')
        raise RuntimeError('COLD_WORKER_DID_NOT_FREEZE_VALID_DESIGN:' + str(dest))
    return receipt


if __name__ == '__main__':
    mp.freeze_support()
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ['input', 'rules', 'prices', 'output']:
        parser.add_argument('--'+key, type=Path, required=True)
    parser.add_argument('--seconds', type=float, default=600.)
    parser.add_argument('--seed', type=int, default=17)
    args = parser.parse_args()
    run(args.input, args.rules, args.prices, args.output, seconds=args.seconds, seed=args.seed)
