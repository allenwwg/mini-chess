"""G0 QA perft d1-d5 baseline across CPython / PyPy (read-only to production).

QA-owned counterpart to DEV's tools/_bb_perft.py (which covers PY/CY/BASE in
one process at shallow depths). Generates one JSON per runtime via --engine
py|cy (run each in its own process, one at a time, -u), then --compare merges
them into a frozen baseline and checks root key, root move ORDER, per-depth
node counts and divide-per-root-move bit-exactly.

Default depths 1..5; depth 5 runs only on sparse endgames unless --all-d5
(startpos d5 ~1.3e8 nodes is too slow for session use). Every node uses
make_move(track_check=False)/undo_move and the state snapshot is asserted
restored on return. ASCII output, line-buffered.

Usage (separate processes, never back-to-back in one shell):
  <cp312 python> -u tools/_bb_perft_qa.py --engine py  --out data/_bb_qa_perft_py.json
  <cp312 python> -u tools/_bb_perft_qa.py --engine cy  --out data/_bb_qa_perft_cy.json
  <pypy>         -u tools/_bb_perft_qa.py --engine py  --out data/_bb_qa_perft_pypy.json
  <cp312 python> -u tools/_bb_perft_qa.py --compare --inputs data/_bb_qa_perft_py.json,data/_bb_qa_perft_cy.json,data/_bb_qa_perft_pypy.json --out data/_bb_qa_perft_baseline.json
"""
import os
import sys
import time
import json
import argparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _bb_common as C


def run_one(args):
    engine = args.engine
    C.install_ascii(os.path.join(C.ROOT, 'tools', '_bb_perft_qa_%s.out' % engine))
    print('=== G0 QA PERFT engine=%s ===' % engine)
    print('python=%s impl=%s head=%s' % (sys.version.split()[0],
                                         sys.implementation.name, C.git_head()))
    mod = C.load_module('mini_chess' if engine == 'py' else 'mini_chess_cy')
    path = getattr(mod, '__file__', '?')
    print('MODULE file=%s sha8=%s' % (path, C.sha8(path)))

    depths = [int(x) for x in args.depths.split(',') if x.strip()]
    positions = C.gen_positions()
    results = {}
    t_all = time.time()
    for pid, spec in positions:
        g = C.fresh(mod)
        C.prepare(g, spec)
        root_key = int(g.get_zobrist_key())
        _, root_moves = C.divide(g, 1)
        entry = {'root_key': root_key, 'root_moves': root_moves, 'depths': {}}
        for d in depths:
            if d == 5 and not args.all_d5 and not pid.startswith('E'):
                print('%s d5 SKIP (endgame-only by default)' % pid)
                continue
            t0 = time.time()
            div, moves = C.divide(g, d)
            total = sum(div.values())
            entry['depths'][str(d)] = {
                'nodes': total,
                'divide': [[list(m), n] for m, n in sorted(div.items())],
            }
            print('%s d%d nodes=%d root_moves=%d time=%.3fs'
                  % (pid, d, total, len(moves), time.time() - t0))
        results[pid] = entry
    doc = {
        'engine': engine,
        'impl': sys.implementation.name,
        'python': sys.version.split()[0],
        'module': path,
        'module_sha8': C.sha8(path),
        'head': C.git_head(),
        'base_seed': C.BASE_SEED,
        'plies': C.PLIES,
        'depths_requested': depths,
        'all_d5': bool(args.all_d5),
        'elapsed_s': round(time.time() - t_all, 2),
        'results': results,
    }
    C.write_json(args.out, doc)
    print('WROTE %s elapsed=%.1fs' % (args.out, doc['elapsed_s']))
    return 0


def compare(args):
    C.install_ascii(os.path.join(C.ROOT, 'tools', '_bb_perft_qa_compare.out'))
    print('=== G0 QA PERFT COMPARE ===')
    paths = [p.strip() for p in args.inputs.split(',') if p.strip()]
    docs = []
    for p in paths:
        with open(p, 'r', encoding='utf-8') as fh:
            d = json.load(fh)
        docs.append(d)
        print('INPUT %s engine=%s impl=%s sha8=%s depths=%s elapsed=%s'
              % (p, d.get('engine'), d.get('impl'), d.get('module_sha8'),
                 d.get('depths_requested'), d.get('elapsed_s')))
    if len(docs) < 2:
        print('COMPARE need >=2 inputs')
        return 1

    ref = docs[0]
    mismatches = []
    for d in docs[1:]:
        rp, dp = ref.get('results', {}), d.get('results', {})
        if set(rp) != set(dp):
            mismatches.append(('POSITIONS', sorted(set(rp) ^ set(dp))))
        for pid in sorted(set(rp) & set(dp)):
            a, b = rp[pid], dp[pid]
            if a.get('root_key') != b.get('root_key'):
                mismatches.append(('ROOT_KEY', pid, a.get('root_key'), b.get('root_key')))
            if a.get('root_moves') != b.get('root_moves'):
                mismatches.append(('ROOT_MOVES_ORDER', pid))
            for depth in sorted(set(a.get('depths', {})) | set(b.get('depths', {}))):
                ea = a.get('depths', {}).get(depth)
                eb = b.get('depths', {}).get(depth)
                if ea is None or eb is None:
                    mismatches.append(('DEPTH_MISSING', pid, depth))
                    continue
                if ea['nodes'] != eb['nodes']:
                    mismatches.append(('NODES', pid, depth, ea['nodes'], eb['nodes']))
                da = {tuple(k): v for k, v in ea['divide']}
                db = {tuple(k): v for k, v in eb['divide']}
                if da != db:
                    bad = [m for m in sorted(set(da) | set(db)) if da.get(m) != db.get(m)]
                    mismatches.append(('DIVIDE', pid, depth, bad[:6]))

    if mismatches:
        for m in mismatches[:30]:
            print('MISMATCH %r' % (m,))
        print('COMPARE FAIL mismatches=%d' % len(mismatches))
        return 1

    baseline = {
        'head': C.git_head(),
        'created': time.strftime('%Y-%m-%d %H:%M:%S'),
        'inputs': [{'path': p, 'engine': d.get('engine'), 'impl': d.get('impl'),
                    'python': d.get('python'), 'module': d.get('module'),
                    'module_sha8': d.get('module_sha8')}
                   for p, d in zip(paths, docs)],
        'prod_hashes': {k: C.sha8(os.path.join(C.ROOT, k))
                        for k in sorted(C.PROD_HASHES)},
        'positions': ref.get('results', {}),
        'note': 'd1-d5 endgames, d1-d4 all positions; startpos d5 only with --all-d5',
    }
    C.write_json(args.out, baseline)
    print('COMPARE PASS positions=%d WROTE %s'
          % (len(baseline['positions']), args.out))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--engine', choices=['py', 'cy'], default='py')
    ap.add_argument('--out', required=True)
    ap.add_argument('--depths', default='1,2,3,4,5')
    ap.add_argument('--all-d5', action='store_true')
    ap.add_argument('--compare', action='store_true')
    ap.add_argument('--inputs', default='')
    args = ap.parse_args()
    if args.compare:
        return compare(args)
    return run_one(args)


if __name__ == '__main__':
    sys.exit(main())
