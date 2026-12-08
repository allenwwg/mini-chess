#!/usr/bin/env python3
"""路线库数据工具：下载/转换/校验/合并古谱与大师对局路线。

用法:
  python tools/build_book_data.py master              # 下载东萍大师对局开局树 -> data/master_book.json
  python tools/build_book_data.py verify <book.json>  # 逐局重放校验着法合法性
  python tools/build_book_data.py stats  <book.json>  # 显示路线库统计
  python tools/build_book_data.py merge  <src> <dst>  # 合并路线到目标库（按 id 去重）

所有着法均为 ICCS/UCI，与 pro_opening_book 完全一致。
"""
import argparse
import io
import json
import os
import sys
import urllib.request
from collections import defaultdict
from contextlib import redirect_stdout

if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(errors='replace')
    except (ValueError, OSError):
        pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from classic_book import ClassicBook, is_iccs  # noqa: E402
from pro_opening_book import ProOpeningBook  # noqa: E402
from mini_chess import ChineseChess  # noqa: E402

MASTER_URL = ('https://raw.githubusercontent.com/isyuhaochen/'
              'Xiangqi-Opening-Trainer/main/data/openings_dataset.json')
RAW_CACHE = os.path.join(ROOT, 'data', '_openings_dataset_raw.json')
MASTER_OUT = os.path.join(ROOT, 'data', 'master_book.json')


def log(msg):
    print(msg, flush=True)


def download_master(force=False):
    if os.path.exists(RAW_CACHE) and not force:
        log(f"[download] 使用缓存: {RAW_CACHE}")
    else:
        log(f"[download] 下载 {MASTER_URL}")
        req = urllib.request.Request(MASTER_URL, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = resp.read()
        with open(RAW_CACHE, 'wb') as f:
            f.write(payload)
        log(f"[download] 已缓存 {len(payload)} 字节")
    with open(RAW_CACHE, encoding='utf-8') as f:
        return json.load(f)


def build_master(out=MASTER_OUT, min_games=2, max_nodes=60000):
    raw = download_master()
    lines = {}
    n_libraries = len(raw.get('libraries', []))
    n_nodes = 0

    for lib in raw.get('libraries', []):
        name = lib.get('name', '')
        tags = {
            'category': lib.get('category', ''),
            'side': lib.get('side', ''),
            'eco': ','.join(lib.get('eco_codes', [])[:6]),
        }

        def walk(node, moves, moves_zh):
            nonlocal n_nodes
            move = node.get('move')
            if is_iccs(move):
                moves = moves + [move.lower()]
                moves_zh = moves_zh + [node.get('move_zh', '')]
            stats = node.get('stats') or {}
            games = int(stats.get('games', 0) or 0)
            if moves and games >= min_games:
                n_nodes += 1
                key = tuple(moves)
                prev = lines.get(key)
                if prev is None or games > prev['weight']:
                    lines[key] = {
                        'source': '东萍大师对局',
                        'name': name,
                        'result': '',
                        'tags': dict(tags, zh=moves_zh),
                        'weight': games,
                        'moves': list(moves),
                        'stats': stats,
                    }
            for child in node.get('children', []) or []:
                walk(child, moves, moves_zh)

        walk(lib.get('tree') or {}, [], [])

    ordered = sorted(lines.values(), key=lambda l: (-l['weight'], l['name']))
    if len(ordered) > max_nodes:
        ordered = ordered[:max_nodes]
    for i, line in enumerate(ordered, 1):
        line['id'] = f"dpxq_{i:05d}"

    payload = {
        'meta': {
            'version': 1,
            'source': raw.get('source', ''),
            'game_count': raw.get('game_count', 0),
            'libraries': n_libraries,
            'description': '东萍大师对局开局树展开的路线库；weight=该路线出现的对局数',
        },
        'lines': ordered,
    }
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, separators=(',', ':'))

    b = ClassicBook(path=out)
    s = b.get_stats()
    log(f"[build] 原始库 {n_libraries} 类 / {raw.get('game_count', 0)} 局")
    log(f"[build] 展开 {len(ordered)} 条路线 -> {out}")
    log(f"[build] {s['positions']} 个局面 / {s['variations']} 个分支 / 最深 {s['max_ply']} 手")
    return out


def verify(path, drop_illegal=False):
    b = ClassicBook(path=path)
    if not b.loaded:
        log(f"[verify] 无法加载 {path}")
        return False
    bad = []
    n_moves = 0
    for line in b.lines:
        # init_board() 不清 move_history/current_player，必须新建实例；
        # 构造时的开局库日志重定向掉，避免刷屏。
        with redirect_stdout(io.StringIO()):
            g = ChineseChess()
        for uci in line['moves']:
            mv = ProOpeningBook.uci_to_engine(uci)
            if mv not in g.get_all_legal_moves():
                bad.append((line.get('id'), uci))
                break
            g.make_move(*mv, track_check=False)
            n_moves += 1
    log(f"[verify] {path}: {len(b.lines)} 条路线 / {n_moves} 手 / 非法 {len(bad)} 条")
    for item in bad[:20]:
        log(f"  BAD {item[0]} {item[1]}")
    if drop_illegal and bad:
        bad_ids = {x[0] for x in bad}
        b.lines = [l for l in b.lines if l.get('id') not in bad_ids]
        b._rebuild()
        b.save(path)
        log(f"[verify] 已剔除 {len(bad_ids)} 条非法路线 -> {path}")
    return not bad


def show_stats(path):
    b = ClassicBook(path=path)
    s = b.get_stats()
    log(json.dumps(s, ensure_ascii=False, indent=2))


def merge(src, dst):
    a = ClassicBook(path=src)
    b = ClassicBook(path=dst)
    if not a.loaded or not b.loaded:
        log('[merge] 源库或目标库无法加载')
        return
    existing = {l.get('id') for l in b.lines}
    added = 0
    for line in a.lines:
        if line.get('id') in existing:
            continue
        b.lines.append(dict(line))
        existing.add(line.get('id'))
        added += 1
    if added:
        b._rebuild()
        b.save(dst)
    log(f"[merge] 新增 {added} 条 -> {dst}")
    log(json.dumps(b.get_stats(), ensure_ascii=False, indent=2))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='cmd', required=True)
    pm = sub.add_parser('master', help='下载并展开东萍大师对局开局树')
    pm.add_argument('--min-games', type=int, default=2)
    pm.add_argument('--max-nodes', type=int, default=60000)
    pm.add_argument('--force-download', action='store_true')
    pv = sub.add_parser('verify', help='重放校验路线合法性')
    pv.add_argument('path')
    pv.add_argument('--drop-illegal', action='store_true')
    ps = sub.add_parser('stats', help='显示路线库统计')
    ps.add_argument('path')
    pg = sub.add_parser('merge', help='合并路线库')
    pg.add_argument('src')
    pg.add_argument('dst')
    args = p.parse_args()

    if args.cmd == 'master':
        if args.force_download:
            download_master(force=True)
        build_master(min_games=args.min_games, max_nodes=args.max_nodes)
    elif args.cmd == 'verify':
        sys.exit(0 if verify(args.path, args.drop_illegal) else 1)
    elif args.cmd == 'stats':
        show_stats(args.path)
    elif args.cmd == 'merge':
        merge(args.src, args.dst)


if __name__ == '__main__':
    main()
