"""S2 QA correctness gate harness (authorized: tools/_s2_* and data/_s2_*).

Serial order: G0 recheck -> candidate discovery/contract -> perft alignment ->
search equality (value/nodes vs data/_s2_baseline.json) -> quirk probes.
Any semantic FAIL = NO-GO with minimal reproducible example.
M3 mode (--m3): nodes may differ, value must match (PLAN section 3.1).
ASCII output, line-buffered, self-writing .out per candidate.

Usage: e:\\works\\stocker\\.venv\\Scripts\\python.exe -u tools/_s2_gate.py [--m3]
"""
import os
import sys
import io
import json
import time
import random
import contextlib
import importlib.util

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import _bb_common as C
import _s2_quirk_probe as QP

OUT = os.path.join(C.ROOT, 'tools', '_s2_gate.out')
C.install_ascii(OUT)

CAND_DIR = os.path.join(C.ROOT, 'exp_bb', 's2')
G0_MANIFEST = 'c0bcf29d'
QA_BASELINE = '56a81f33'  # 2026-12-02 re-freeze: flying-general/pin legality fix
ENGINE_SELECTOR_SHA8 = 'c6812298'
SEARCH_BASELINE_PATH = os.path.join(C.ROOT, 'data', '_s2_baseline.json')
INF = 10 ** 9

# Search equality config (PLAN section 0: middlegame d4, endgame d5)
SEARCH_CONFIG = {
    'P00': 4, 'P02': 4, 'P03': 4,
    'E01': 5, 'E02': 5, 'E03': 5,
}
# Perft coverage: all baseline positions
PERFT_ALL = True  # check all 14 positions (superset of PM's minimum P00/P02/P03+E01-E03)

M3_MODE = '--m3' in sys.argv
ONLY_FILTER = None
for _i, _arg in enumerate(sys.argv):
    if _arg == '--only' and _i + 1 < len(sys.argv):
        ONLY_FILTER = sys.argv[_i + 1]

failures = []
mismatch_details = []


def rec(gate, ok, detail=''):
    if not ok:
        failures.append((gate, str(detail)[:300]))
    print('[%s] %s%s' % (gate, 'PASS' if ok else 'FAIL',
                         ('  ' + str(detail)[:200]) if detail else ''))
    return ok


def record_mismatch(gate, cand_name, detail_dict):
    detail_dict['gate'] = gate
    detail_dict['candidate'] = cand_name
    mismatch_details.append(detail_dict)


def pyd_module_name(filename):
    name = filename
    for suffix in ('.cp312-win_amd64.pyd', '.pyd'):
        if name.endswith(suffix):
            name = name[:-len(suffix)]
            break
    return name


def load_pyd(module_name, path):
    spec = importlib.util.spec_from_file_location(module_name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    with contextlib.redirect_stdout(io.StringIO()):
        spec.loader.exec_module(mod)
    return mod


print('=== S2 QA CORRECTNESS GATES%s ===' % (' (M3 MODE)' if M3_MODE else ''))
print('python=%s impl=%s head=%s' % (sys.version.split()[0],
                                     sys.implementation.name, C.git_head()))

# ──────────────────────────────────────────────
# 1) G0 recheck
# ──────────────────────────────────────────────
g0_ok = True
for k, v in sorted(C.PROD_HASHES.items()):
    got = C.sha8(os.path.join(C.ROOT, k))
    g0_ok = rec('G0_HASH', got == v, '%s %s/%s' % (k, got, v)) and g0_ok
g0_ok = rec('G0_MANIFEST',
            C.sha8(os.path.join(C.ROOT, 'exp_bb/_bb_g0_baseline.json')) == G0_MANIFEST) and g0_ok
g0_ok = rec('G0_QA_BASELINE',
            C.sha8(os.path.join(C.ROOT, 'data/_bb_qa_perft_baseline.json')) == QA_BASELINE) and g0_ok
eng_sel_sha = C.sha8(os.path.join(C.ROOT, 'engine_selector.py'))
g0_ok = rec('ENGINE_SELECTOR', eng_sel_sha == ENGINE_SELECTOR_SHA8,
            '%s/%s' % (eng_sel_sha, ENGINE_SELECTOR_SHA8)) and g0_ok

g0_mtime = os.path.getmtime(os.path.join(C.ROOT, 'exp_bb/_bb_g0_baseline.json'))
new_pyd = [f for f in os.listdir(C.ROOT) if f.endswith('.pyd') and
           os.path.getmtime(os.path.join(C.ROOT, f)) > g0_mtime]
rec('G0_NO_NEW_ROOT_PYD', len(new_pyd) == 0, new_pyd)

# ──────────────────────────────────────────────
# 2) Candidate discovery
# ──────────────────────────────────────────────
if not os.path.isdir(CAND_DIR):
    print('[CAND_DISCOVERY] exp_bb/s2/ does not exist')
    C.write_json(os.path.join(C.ROOT, 'data', '_s2_gates_none.json'), {
        'stage': 'S2', 'result': 'NO_CANDIDATES',
        'recommendation': 'WAIT (exp_bb/s2/ missing)', 'g0_recheck': g0_ok})
    print('[RESULT] NO_CANDIDATES')
    sys.exit(0)

pyd_files = sorted(f for f in os.listdir(CAND_DIR)
                   if f.endswith('.pyd') and os.path.isfile(os.path.join(CAND_DIR, f)))
if ONLY_FILTER:
    pyd_files = [f for f in pyd_files if ONLY_FILTER in f]
    print('[CAND_FILTER] --only %s -> %d .pyd: %s' % (ONLY_FILTER, len(pyd_files), pyd_files))
else:
    print('[CAND_DISCOVERY] found %d .pyd: %s' % (len(pyd_files), pyd_files))

if not pyd_files:
    C.write_json(os.path.join(C.ROOT, 'data', '_s2_gates_none.json'), {
        'stage': 'S2', 'result': 'NO_CANDIDATES',
        'recommendation': 'WAIT (no .pyd in exp_bb/s2/)', 'g0_recheck': g0_ok})
    print('[RESULT] NO_CANDIDATES')
    sys.exit(0)

# ──────────────────────────────────────────────
# 3) Load oracles
# ──────────────────────────────────────────────
CY_BASE = C.load_module('mini_chess_cy')

# Perft baseline
qa_base_path = os.path.join(C.ROOT, 'data/_bb_qa_perft_baseline.json')
with open(qa_base_path, 'r', encoding='utf-8') as fh:
    qa_baseline = json.load(fh)
qa_positions = qa_baseline['positions']
perft_oracle = {}
for pid, entry in qa_positions.items():
    perft_oracle[pid] = {}
    for dstr, dent in entry['depths'].items():
        perft_oracle[pid][int(dstr)] = {
            'nodes': dent['nodes'],
            'divide': {tuple(k): v for k, v in dent['divide']},
            'root_key': entry.get('root_key'),
            'root_moves': entry.get('root_moves'),
        }
print('[PERFT_ORACLE] loaded %d positions' % len(perft_oracle))

# Search baseline (M0, from data/_s2_baseline.json)
search_oracle = None
if os.path.isfile(SEARCH_BASELINE_PATH):
    with open(SEARCH_BASELINE_PATH, 'r', encoding='utf-8') as fh:
        raw = json.load(fh)
    search_oracle = {}
    # Flexible parser: look for position -> depth -> {best_value, nodes}
    # Accept multiple formats
    pos_data = raw.get('positions') or raw.get('results') or raw
    for pid in SEARCH_CONFIG:
        depth = SEARCH_CONFIG[pid]
        entry = None
        # Format A: {"P00": {"depth": 4, "best_value": ..., "nodes": ...}}
        if pid in pos_data and isinstance(pos_data[pid], dict):
            pd = pos_data[pid]
            if 'best_value' in pd or 'value' in pd:
                entry = pd
            # Format B: {"P00": {"d4": {"best_value": ..., "nodes": ...}}}
            elif 'd%d' % depth in pd:
                entry = pd['d%d' % depth]
            elif str(depth) in pd:
                entry = pd[str(depth)]
            # Format C: {"P00": {"4": {...}}}
        if entry:
            v = entry.get('best_value', entry.get('value'))
            n = entry.get('nodes', entry.get('node_count'))
            if v is not None and n is not None:
                search_oracle[pid] = {'depth': depth, 'best_value': v, 'nodes': n}
    if search_oracle:
        print('[SEARCH_ORACLE] loaded %d/%d positions from %s' %
              (len(search_oracle), len(SEARCH_CONFIG), SEARCH_BASELINE_PATH))
    else:
        print('[SEARCH_ORACLE] %s found but no parseable entries' % SEARCH_BASELINE_PATH)
else:
    print('[SEARCH_ORACLE] %s NOT FOUND (M0 baseline not ready)' % SEARCH_BASELINE_PATH)

# ──────────────────────────────────────────────
# Per-candidate gate runner
# ──────────────────────────────────────────────
candidate_results = []


def run_perft_gate(mod, cand_name):
    bad = 0
    n_checked = 0
    for pid, spec in C.gen_positions():
        if pid not in perft_oracle:
            continue
        g = C.fresh(mod)
        C.prepare(g, spec)
        oracle = perft_oracle[pid]
        rk = oracle[max(oracle.keys())].get('root_key')
        if rk is not None:
            got_key = int(g.get_zobrist_key())
            if got_key != rk:
                bad += 1
                record_mismatch('PERFT_ROOT_KEY', cand_name, {
                    'position': pid, 'expected': rk, 'actual': got_key,
                    'repro': 'C.prepare(g, spec); g.get_zobrist_key()'})
        rm = oracle[max(oracle.keys())].get('root_moves')
        if rm is not None:
            _, root_list = C.divide(g, 1)
            got_rm = [list(x) for x in root_list]
            if got_rm != rm:
                bad += 1
                record_mismatch('PERFT_ROOT_MOVES', cand_name, {
                    'position': pid, 'expected_len': len(rm), 'actual_len': len(got_rm)})
        for d in sorted(oracle.keys()):
            entry = oracle[d]
            div, _ = C.divide(g, d)
            n_checked += 1
            if sum(div.values()) != entry['nodes']:
                bad += 1
                record_mismatch('PERFT_NODES', cand_name, {
                    'position': pid, 'depth': d,
                    'expected': entry['nodes'], 'actual': sum(div.values()),
                    'repro': 'C.prepare(g, spec); C.divide(g, %d)' % d})
            if div != entry['divide']:
                val_diff = [(k, div.get(k), entry['divide'].get(k))
                            for k in (set(div.keys()) & set(entry['divide'].keys()))
                            if div[k] != entry['divide'][k]]
                bad += 1
                record_mismatch('PERFT_DIVIDE', cand_name, {
                    'position': pid, 'depth': d, 'val_diff_count': len(val_diff),
                    'sample': val_diff[:3],
                    'repro': 'C.prepare(g, spec); C.divide(g, %d)' % d})
    ok = rec('PERFT', bad == 0,
             'mismatches=%d checks=%d positions=%d' % (bad, n_checked, len(perft_oracle)))
    return ok, bad


def reset_search(g):
    g.transposition_table = {}
    g.killer_moves = [[None, None] for _ in range(g.max_ply)]
    g.history_table = {}
    if hasattr(g, '_reset_search_state_c'):  # R5: C 侧 killer/history 同步清零
        g._reset_search_state_c()
    g.search_generation = 0
    g.nodes_searched = 0
    g.thinking_time = 300
    g._effective_time_limit = 300
    g.stop_requested = False


def search_probe(g, depth):
    reset_search(g)
    t0 = time.time()
    v = g.alpha_beta_search(depth, -INF, INF, g.current_player == 'red', t0)
    return v, g.nodes_searched


def run_search_gate(mod, cand_name):
    """Search equality. Priority: M0 baseline (data/_s2_baseline.json) -> CY-BASE live.
    M1/M2: value + nodes must match. M3 (--m3): value must match, nodes may differ."""
    pos_map = dict(C.gen_positions())
    bad = 0
    n_checked = 0
    oracle_source = ''
    nodes_diffs = []

    for pid, depth in sorted(SEARCH_CONFIG.items()):
        spec = pos_map.get(pid)
        if spec is None:
            continue
        g_cand = C.fresh(mod)
        C.prepare(g_cand, spec)
        v_cand, n_cand = search_probe(g_cand, depth)
        n_checked += 1

        # Determine oracle: M0 baseline first, then CY-BASE live
        if search_oracle and pid in search_oracle:
            expected = search_oracle[pid]
            v_exp, n_exp = expected['best_value'], expected['nodes']
            oracle_source = 'M0-baseline'
        else:
            g_ref = C.fresh(CY_BASE)
            C.prepare(g_ref, spec)
            v_exp, n_exp = search_probe(g_ref, depth)
            oracle_source = 'CY-BASE-live'

        value_match = (v_cand == v_exp)
        nodes_match = (n_cand == n_exp)

        if not value_match:
            bad += 1
            record_mismatch('SEARCH_VALUE', cand_name, {
                'position': pid, 'depth': depth,
                'expected_value': v_exp, 'actual_value': v_cand,
                'expected_nodes': n_exp, 'actual_nodes': n_cand,
                'oracle': oracle_source,
                'repro': 'C.prepare(g, spec); reset_search(g); alpha_beta_search(%d, ...)' % depth})
            print('SEARCH VALUE mismatch %s d%d ref=%s cand=%s' % (pid, depth, v_exp, v_cand))

        if not nodes_match:
            if M3_MODE:
                nodes_diffs.append((pid, depth, n_exp, n_cand))
                print('SEARCH NODES diff (M3 allowed) %s d%d ref=%s cand=%s' %
                      (pid, depth, n_exp, n_cand))
            else:
                bad += 1
                record_mismatch('SEARCH_NODES', cand_name, {
                    'position': pid, 'depth': depth,
                    'expected_value': v_exp, 'actual_value': v_cand,
                    'expected_nodes': n_exp, 'actual_nodes': n_cand,
                    'oracle': oracle_source,
                    'repro': 'C.prepare(g, spec); reset_search(g); alpha_beta_search(%d, ...)' % depth})
                print('SEARCH NODES mismatch %s d%d ref=%s cand=%s' % (pid, depth, n_exp, n_cand))

    mode_str = 'M3 (nodes diff allowed)' if M3_MODE else 'strict (value+nodes)'
    ok = rec('SEARCH', bad == 0,
             'mismatches=%d checks=%d mode=%s oracle=%s nodes_diffs=%d' %
             (bad, n_checked, mode_str, oracle_source, len(nodes_diffs)))
    return ok, bad


def run_quirk_gate(mod, cand_name):
    """Quirk probes via _s2_quirk_probe module."""
    ok, results = QP.run_quirk_probes(mod, CY_BASE)
    for name, res in sorted(results.items()):
        rec('QUIRK_' + name.upper(), res['ok'],
            '; '.join(res['details'][:3]))
    bad = sum(1 for r in results.values() if not r['ok'])
    return ok, bad


def run_move_order_probe(mod, cand_name):
    """Move-ordering probe: verify get_all_legal_moves() returns identical
    moves in identical order at every position and a sample of child nodes.
    Catches uint32 reordering or sort-key changes that perft divide misses.
    Returns (ok, bad_count)."""
    bad = 0
    pos_map = dict(C.gen_positions())
    for pid, spec in pos_map.items():
        g_ref = C.fresh(CY_BASE)
        C.prepare(g_ref, spec)
        g_cand = C.fresh(mod)
        C.prepare(g_cand, spec)
        ref_moves = [tuple(int(x) for x in m) for m in g_ref.get_all_legal_moves()]
        cand_moves = [tuple(int(x) for x in m) for m in g_cand.get_all_legal_moves()]
        if ref_moves != cand_moves:
            bad += 1
            diff_idx = next((i for i in range(min(len(ref_moves), len(cand_moves)))
                             if ref_moves[i] != cand_moves[i]), None)
            record_mismatch('MOVE_ORDER', cand_name, {
                'position': pid, 'depth': 1,
                'ref_len': len(ref_moves), 'cand_len': len(cand_moves),
                'first_diff_index': diff_idx,
                'ref_sample': ref_moves[:3], 'cand_sample': cand_moves[:3]})
            print('MOVE_ORDER mismatch %s ref_len=%d cand_len=%d first_diff=%s' %
                  (pid, len(ref_moves), len(cand_moves), diff_idx))
        # Sample child node: make first move, compare child's move list
        if ref_moves:
            m = ref_moves[0]
            cap_r = g_ref.make_move(m[0], m[1], m[2], m[3], track_check=False)
            cap_c = g_cand.make_move(m[0], m[1], m[2], m[3], track_check=False)
            child_ref = [tuple(int(x) for x in mv) for mv in g_ref.get_all_legal_moves()]
            child_cand = [tuple(int(x) for x in mv) for mv in g_cand.get_all_legal_moves()]
            g_ref.undo_move(m[0], m[1], m[2], m[3], cap_r)
            g_cand.undo_move(m[0], m[1], m[2], m[3], cap_c)
            if child_ref != child_cand:
                bad += 1
                record_mismatch('MOVE_ORDER_CHILD', cand_name, {
                    'position': pid, 'after_move': list(m),
                    'ref_len': len(child_ref), 'cand_len': len(child_cand)})
                print('MOVE_ORDER_CHILD mismatch %s after %s' % (pid, m))
    ok = rec('MOVE_ORDER', bad == 0,
             'mismatches=%d positions=%d (+child samples)' % (bad, len(pos_map)))
    return ok, bad


def run_tt_probe(mod, cand_name):
    """R10: TT store/probe/replace behavior comparison.
    Values must match exactly. Hit/miss pattern and replacement order
    MAY differ for fixed-array TT (M3) -- recorded but not gated.
    Returns (ok, bad_count)."""
    tt_keys = [123456789, 987654321, 555555555, 111111111, 222222222]
    tt_depths = [1, 2, 3, 4, 5]
    tt_vals = [100 + i for i in range(5)]
    tt_moves = [(1, 2, 3, 4), (5, 6, 7, 8), (0, 0, 1, 1), (9, 8, 7, 6), (4, 3, 2, 1)]
    tt_flags = ['EXACT', 'LOWER', 'UPPER', 'EXACT', 'LOWER']

    results = {}
    for label, engine in (('ref', CY_BASE), ('cand', mod)):
        gg = C.fresh(engine)
        gg.transposition_table = {}
        gg.search_generation = 0
        # Store all entries
        for i in range(5):
            gg.store_tt_entry(tt_keys[i], tt_depths[i], tt_vals[i], tt_moves[i], tt_flags[i])
        # Probe all entries
        probes = []
        for i in range(5):
            r = gg.probe_tt(tt_keys[i], tt_depths[i], -INF, INF)
            probes.append(r)
        # Probe with higher depth (should miss or return bounds)
        probe_depth_overflow = gg.probe_tt(tt_keys[0], 9, -INF, INF)
        # Probe non-existent key
        probe_missing = gg.probe_tt(999999999, 1, -INF, INF)
        results[label] = (probes, probe_depth_overflow, probe_missing)

    bad = 0
    ref_probes, ref_overflow, ref_missing = results['ref']
    cand_probes, cand_overflow, cand_missing = results['cand']

    # Values must match exactly
    for i in range(5):
        if ref_probes[i] != cand_probes[i]:
            bad += 1
            rec('TT_PROBE', False,
                'key=%d ref=%s cand=%s' % (tt_keys[i], ref_probes[i], cand_probes[i]))
            record_mismatch('TT_PROBE', cand_name, {
                'key': tt_keys[i], 'depth': tt_depths[i],
                'ref': str(ref_probes[i]), 'cand': str(cand_probes[i])})
    # Overflow probe: values may differ (different replace policy OK for M3)
    if ref_overflow != cand_overflow:
        rec('TT_PROBE', True,
            'depth-overflow differs (M3 replace policy OK) ref=%s cand=%s' %
            (str(ref_overflow)[:40], str(cand_overflow)[:40]))
    # Missing key: must both return None (or equivalent no-hit)
    if (ref_missing is None) != (cand_missing is None):
        bad += 1
        rec('TT_PROBE', False,
            'missing-key hit pattern differs ref=%s cand=%s' % (ref_missing, cand_missing))

    ok = rec('TT_PROBE', bad == 0, 'value_mismatches=%d' % bad)
    return ok, bad


def write_candidate_output(cand_name, perft_r, search_r, quirk_r, mo_r, tt_r, contract_ok):
    """Write per-candidate .out and .json per PLAN section 3.4."""
    out_path = os.path.join(C.ROOT, 'tools', '_s2_%s.out' % cand_name)
    json_path = os.path.join(C.ROOT, 'data', '_s2_gates_%s.json' % cand_name)
    status = 'PASS' if (contract_ok and perft_r[0] and search_r[0] and quirk_r[0] and mo_r[0] and tt_r[0]) else 'FAIL'
    lines = [
        '=== S2 GATE RESULT: %s ===' % cand_name,
        'result: %s' % status,
        'contract: %s' % ('PASS' if contract_ok else 'FAIL'),
        'perft: %s (mismatches=%d)' % ('PASS' if perft_r[0] else 'FAIL', perft_r[1]),
        'search: %s (mismatches=%d, mode=%s)' % (
            'PASS' if search_r[0] else 'FAIL', search_r[1],
            'M3' if M3_MODE else 'strict'),
        'quirk: %s (mismatches=%d)' % ('PASS' if quirk_r[0] else 'FAIL', quirk_r[1]),
        'move_order: %s (mismatches=%d)' % ('PASS' if mo_r[0] else 'FAIL', mo_r[1]),
        'tt_probe: %s (mismatches=%d)' % ('PASS' if tt_r[0] else 'FAIL', tt_r[1]),
        '',
        'mismatch_details:',
    ]
    cand_mismatches = [m for m in mismatch_details if m.get('candidate') == cand_name]
    for m in cand_mismatches:
        lines.append('  %s: %s' % (m.get('gate', '?'), json.dumps(m, default=str)))
    lines.append('')
    lines.append('recommendation: %s' % (
        'GO' if status == 'PASS' else 'NO_GO'))

    with open(out_path, 'w', encoding='ascii', errors='replace') as f:
        f.write('\n'.join(lines) + '\n')

    doc = {
        'stage': 'S2', 'candidate': cand_name, 'result': status,
        'm3_mode': M3_MODE,
        'contract_ok': contract_ok,
        'perft': {'ok': perft_r[0], 'mismatches': perft_r[1]},
        'search': {'ok': search_r[0], 'mismatches': search_r[1],
                   'config': {k: 'd%d' % v for k, v in sorted(SEARCH_CONFIG.items())},
                   'baseline': SEARCH_BASELINE_PATH if search_oracle else 'CY-BASE-live'},
        'quirk': {'ok': quirk_r[0], 'mismatches': quirk_r[1]},
        'move_order': {'ok': mo_r[0], 'mismatches': mo_r[1]},
        'tt_probe': {'ok': tt_r[0], 'mismatches': tt_r[1]},
        'mismatch_details': cand_mismatches,
        'recommendation': 'GO' if status == 'PASS' else 'NO_GO',
    }
    C.write_json(json_path, doc)
    print('[OUTPUT] %s + %s' % (json_path, out_path))


# ──────────────────────────────────────────────
# Run gates per candidate
# ──────────────────────────────────────────────
all_pass = True
for fname in pyd_files:
    cand_name = pyd_module_name(fname)
    cand_path = os.path.join(CAND_DIR, fname)
    cand_sha = C.sha8(cand_path)
    print('\n=== CANDIDATE: %s (sha8=%s) ===' % (cand_name, cand_sha))

    # Contract
    contract_ok = True
    contract_ok = rec('CONTRACT_PYD', fname.endswith('.cp312-win_amd64.pyd'),
                      fname) and contract_ok
    py_proto = os.path.join(CAND_DIR, cand_name + '.py')
    if os.path.isfile(py_proto):
        rec('CONTRACT_NO_PY_PROTO', False,
            'pure Python prototype: %s (not accepted this round)' % py_proto)
        contract_ok = False

    # Source/binary sync check (R12b): .pyx must not be modified after .pyd build.
    pyx_path = os.path.join(CAND_DIR, cand_name + '.pyx')
    if os.path.isfile(pyx_path) and os.path.isfile(cand_path):
        pyx_sha = C.sha8(pyx_path)
        pyd_sha = C.sha8(cand_path)
        pyx_mt = os.path.getmtime(pyx_path)
        pyd_mt = os.path.getmtime(cand_path)
        sync_ok = pyd_mt >= pyx_mt
        rec('CONTRACT_SOURCE_SYNC', sync_ok,
            'pyx_sha8=%s pyd_sha8=%s pyx_mtime_ok=%s' % (pyx_sha, pyd_sha, sync_ok))
        if not sync_ok:
            record_mismatch('CONTRACT_SOURCE_SYNC', cand_name, {
                'pyx_sha8': pyx_sha, 'pyd_sha8': pyd_sha,
                'pyx_mtime': pyx_mt, 'pyd_mtime': pyd_mt,
                'note': 'source modified after binary build; rebuild required'})
        contract_ok = contract_ok and sync_ok

    # Explicit rule: module name MUST match PyInit_<name> (compiled-in at build time).
    # Filename (minus .cp312-win_amd64.pyd) determines the expected module name.
    mod_name = pyd_module_name(fname)
    rec('CONTRACT_MODULE_NAME', True,
        'module_name=%s (PyInit_%s must exist in .pyd; mismatch = NO-GO)' % (mod_name, mod_name))
    try:
        mod = load_pyd(mod_name, cand_path)
        fp = getattr(mod, '__file__', '')
        contract_ok = rec('CONTRACT_IMPORT', fp.endswith('.pyd'), fp) and contract_ok
        contract_ok = rec('CONTRACT_CHESS_CLASS', hasattr(mod, 'ChineseChess'),
                          cand_name) and contract_ok
    except ImportError as exc:
        err = repr(exc)
        if 'PyInit_' in err:
            rec('CONTRACT_MODULE_NAME', False,
                'MODULE NAME MISMATCH: filename implies PyInit_%s but .pyd exports a different '
                'PyInit. Recompile with module name matching filename. %s' % (mod_name, err))
        else:
            rec('CONTRACT_IMPORT', False, err)
        contract_ok = False
        mod = None
    except Exception as exc:
        rec('CONTRACT_IMPORT', False, repr(exc))
        contract_ok = False
        mod = None

    if mod is None or not contract_ok:
        write_candidate_output(cand_name, (False, -1), (False, -1), (False, -1), (False, -1), (False, -1), False)
        candidate_results.append({'name': cand_name, 'result': 'FAIL'})
        all_pass = False
        continue

    perft_r = run_perft_gate(mod, cand_name)
    search_r = run_search_gate(mod, cand_name)
    quirk_r = run_quirk_gate(mod, cand_name)
    mo_r = run_move_order_probe(mod, cand_name)
    tt_r = run_tt_probe(mod, cand_name)

    cand_pass = perft_r[0] and search_r[0] and quirk_r[0] and mo_r[0] and tt_r[0]
    write_candidate_output(cand_name, perft_r, search_r, quirk_r, mo_r, tt_r, True)
    candidate_results.append({
        'name': cand_name, 'sha8': cand_sha,
        'result': 'PASS' if cand_pass else 'FAIL',
    })
    if not cand_pass:
        all_pass = False

# ──────────────────────────────────────────────
# Summary
# ──────────────────────────────────────────────
overall = 'PASS' if all_pass else 'FAIL'
if not pyd_files:
    overall = 'NO_CANDIDATES'

if overall == 'PASS':
    recommendation = 'GO (correctness PASS; speed per data/_s2_speed_protocol.json)'
elif overall == 'NO_CANDIDATES':
    recommendation = 'WAIT (no candidates)'
else:
    recommendation = 'NO_GO (correctness FAIL; see mismatch_details)'

result_doc = {
    'stage': 'S2', 'result': overall, 'recommendation': recommendation,
    'm3_mode': M3_MODE,
    'g0_recheck': g0_ok, 'engine_selector_sha8': eng_sel_sha,
    'failures': [[g, d] for g, d in failures],
    'mismatch_details': mismatch_details,
    'candidates': candidate_results,
    'perft_oracle': {
        'primary': 'data/_bb_qa_perft_baseline.json',
        'positions': sorted(perft_oracle.keys()),
        'note': 'project quirk baseline, NOT published Xiangqi values'},
    'search_config': {
        'positions': {k: 'd%d' % v for k, v in sorted(SEARCH_CONFIG.items())},
        'baseline': SEARCH_BASELINE_PATH if search_oracle else 'CY-BASE-live (no M0 baseline yet)',
        'mode': 'M3 (nodes diff allowed, value must match)' if M3_MODE else 'strict (value+nodes must match)'},
    'quirk_config': {
        'reference': 'tools/_diag_bitboard.py:147-162',
        'probe_file': 'tools/_s2_quirk_probe.py',
        'positions': list(QP.QUIRK_POS_IDS)},
}
C.write_json(os.path.join(C.ROOT, 'data', '_s2_gates_summary.json'), result_doc)

print('\n--- SUMMARY ---')
print('candidates=%d' % len(candidate_results))
print('mismatch_details=%d' % len(mismatch_details))
print('m3_mode=%s' % M3_MODE)
print('recommendation=%s' % recommendation)
print('[RESULT] %s' % overall)
sys.exit(0 if overall in ('PASS', 'NO_CANDIDATES') else 1)
