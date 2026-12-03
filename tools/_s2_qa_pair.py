"""QA independent +-5% paired-A/B recheck (generic, QA-owned outputs).
Never clobbers dev artifacts. v1.3 interleaved pairing, alternating order per
rep, median of paired ratios, warmup uncounted, gc disabled during timed probes,
per-rep timestamp + same-engine throttle detection.
Usage: python -u tools/_s2_qa_pair.py --cand <module> --base <module> --gap 1.0 --tag <label>
"""
import os
import sys
import gc
import json
import time
import datetime
import statistics
import importlib.util
import contextlib
import io

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import _bb_common as C  # noqa: E402

CAND = 'mini_chess_cy_s2_m2bc'
BASE = 'mini_chess_cy_s2_m1'
GAP = 1.0
TAG = 'qa'
argv = sys.argv[1:]
for i, a in enumerate(argv):
    if a == '--cand' and i + 1 < len(argv):
        CAND = argv[i + 1]
    elif a == '--base' and i + 1 < len(argv):
        BASE = argv[i + 1]
    elif a == '--gap' and i + 1 < len(argv):
        GAP = float(argv[i + 1])
    elif a == '--tag' and i + 1 < len(argv):
        TAG = argv[i + 1]

OUT = os.path.join(ROOT, 'tools', '_s2_qa_pair_%s_vs_%s_%s.out' % (CAND, BASE, TAG))
JSON = os.path.join(ROOT, 'data', '_s2_speed_%s_vs_%s_pair_qa_%s.json' % (CAND, BASE, TAG))
_fh = open(OUT, 'w', encoding='ascii', errors='replace')


def emit(msg):
    line = str(msg).encode('ascii', 'replace').decode('ascii')
    print(line)
    _fh.write(line + '\n')
    _fh.flush()
    sys.stdout.flush()


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    with contextlib.redirect_stdout(io.StringIO()):
        spec.loader.exec_module(mod)
    return mod


INF = 10 ** 9
REPS = 5
WARMUP = 1
PID_DEPTH = {'P00': 4, 'P02': 4, 'P03': 4}
cand_path = os.path.join(ROOT, 'exp_bb', 's2', CAND + '.cp312-win_amd64.pyd')
base_path = os.path.join(ROOT, 'exp_bb', 's2', BASE + '.cp312-win_amd64.pyd')
_prev_nps = {}
_seq = [0]


def probe(mod, spec, depth, tag):
    g = C.fresh(mod)
    C.prepare(g, spec)
    g.transposition_table = {}
    g.killer_moves = [[None, None] for _ in range(g.max_ply)]
    g.history_table = {}
    g.search_generation = 0
    g.nodes_searched = 0
    g.thinking_time = 300
    g._effective_time_limit = 300
    g.stop_requested = False
    gc.collect()
    gc.disable()
    try:
        t0 = time.time()
        v = g.alpha_beta_search(depth, -INF, INF, g.current_player == 'red', t0)
        dt = time.time() - t0
    finally:
        gc.enable()
    nodes = int(g.nodes_searched)
    rec = {
        'value': v, 'search_nodes': nodes, 'elapsed_s': dt,
        'nps': (nodes / dt) if dt > 0 else 0.0,
        'wall_timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    _seq[0] += 1
    rec['sequence_number'] = _seq[0]
    prev = _prev_nps.get(tag)
    rec['throttled'] = bool(prev is not None and rec['nps'] < prev * 0.8)
    if not rec['throttled']:
        _prev_nps[tag] = rec['nps']
    return rec


def main():
    emit('=== QA INDEPENDENT PAIR RECHECK %s vs %s (gap=%.1fs tag=%s) ===' %
         (CAND, BASE, GAP, TAG))
    emit('python=%s impl=%s head=%s' % (sys.version.split()[0],
                                        sys.implementation.name, C.git_head()))
    emit('cand=%s sha8=%s' % (CAND, C.sha8(cand_path)))
    emit('base=%s sha8=%s' % (BASE, C.sha8(base_path)))
    emit('reps=%d warmup=%d gap=%.1fs positions=%s' %
         (REPS, WARMUP, GAP, ','.join(PID_DEPTH)))
    cand = load(CAND, cand_path)
    base = load(BASE, base_path)
    specs = dict(C.gen_positions())
    doc = {
        'schema': 'cython-speed/0/S2-qa-pair-recheck',
        'created': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'protocol': {
            'version': '1.3', 'mode': 'interleaved_paired', 'qa_independent': True,
            'reps': REPS, 'warmup': WARMUP, 'rep_interval_s': GAP,
            'nps_formula': 'nodes_searched / wall_seconds', 'time_source': 'time.time()',
            'gc': 'disabled during timed probes',
            'against': BASE, 'candidate': CAND,
            'cand_sha8': C.sha8(cand_path), 'base_sha8': C.sha8(base_path),
        },
        'positions': {},
    }
    last_end = [0.0]

    def gap():
        if last_end[0] > 0:
            wait = GAP - (time.time() - last_end[0])
            if wait > 0:
                time.sleep(wait)

    for pid, depth in PID_DEPTH.items():
        spec = specs[pid]
        probe(cand, spec, depth, CAND)
        probe(base, spec, depth, BASE)
        pairs = []
        emit('')
        emit('--- %s d%d ---' % (pid, depth))
        for i in range(REPS):
            gap()
            if i % 2 == 0:
                rc = probe(cand, spec, depth, CAND)
                rb = probe(base, spec, depth, BASE)
                order = 'cand-base'
            else:
                rb = probe(base, spec, depth, BASE)
                rc = probe(cand, spec, depth, CAND)
                order = 'base-cand'
            last_end[0] = time.time()
            ratio = rc['nps'] / rb['nps'] if rb['nps'] > 0 else None
            pr = {
                'pair': i + 1, 'order': order, 'cand': rc, 'base': rb,
                'ratio_nps': ratio,
                'value_equal': rc['value'] == rb['value'],
                'nodes_equal': rc['search_nodes'] == rb['search_nodes'],
            }
            pairs.append(pr)
            emit('pair%d order=%s cand_nps=%.0f(%d) base_nps=%.0f(%d) ratio=%.4f '
                 'value_eq=%s nodes_eq=%s%s%s' %
                 (i + 1, order, rc['nps'], rc['search_nodes'],
                  rb['nps'], rb['search_nodes'], ratio or 0.0,
                  pr['value_equal'], pr['nodes_equal'],
                  ' CAND_THROTTLED' if rc['throttled'] else '',
                  ' BASE_THROTTLED' if rb['throttled'] else ''))
        ratios = [p['ratio_nps'] for p in pairs if p['ratio_nps']]
        doc['positions'][pid] = {
            'depth': depth, 'pairs': pairs,
            'median_ratio': statistics.median(ratios) if ratios else None,
            'min_ratio': min(ratios) if ratios else None,
            'max_ratio': max(ratios) if ratios else None,
            'throttled_pairs': sum(1 for p in pairs
                                   if p['cand']['throttled'] or p['base']['throttled']),
            'all_value_equal': all(p['value_equal'] for p in pairs),
            'all_nodes_equal': all(p['nodes_equal'] for p in pairs),
        }
        s = doc['positions'][pid]
        emit('SUMMARY %s d%d %s/%s median=%.4f range=[%.4f,%.4f] '
             'throttled=%d value_eq=%s nodes_eq=%s' %
             (pid, depth, CAND, BASE, s['median_ratio'], s['min_ratio'], s['max_ratio'],
              s['throttled_pairs'], s['all_value_equal'], s['all_nodes_equal']))

    with open(JSON, 'w', encoding='utf-8') as fj:
        json.dump(doc, fj, indent=1, ensure_ascii=True)
    emit('json=%s' % JSON)
    emit('[OK] QA_PAIR_RECHECK_DONE')


if __name__ == '__main__':
    try:
        main()
        rc = 0
    except BaseException:
        import traceback
        emit('EXCEPTION:\n' + traceback.format_exc())
        rc = 2
    _fh.close()
    sys.exit(rc)
