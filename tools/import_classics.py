#!/usr/bin/env python3
"""把中文着法古谱文本转成 ICCS 路线并合并进路线库。

用法:
    python tools/import_classics.py data/classics_zcdwds_raw.txt --dry-run
    python tools/import_classics.py data/classics_zcdwds_raw.txt \
        --out data/classic_book.json

文本格式：
    ## 来源 / 局名
    1. 炮八平五 炮2平5
    2. 马八进七 马2进3

每局从初始局面重放；任何一手匹配不到合法着法即整局作废并原因落盘。
"""
import argparse
import io
import json
import os
import re
import sys
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from cn_notation import cn_to_move, extract_moves  # noqa: E402
from classic_book import ClassicBook  # noqa: E402
from mini_chess import ChineseChess  # noqa: E402
from pro_opening_book import ProOpeningBook  # noqa: E402


def parse_sections(text):
    sections = []
    cur = None
    for line in text.splitlines():
        if line.startswith('##'):
            head = line.lstrip('#').strip()
            if ' / ' in head:
                source, name = [x.strip() for x in head.split(' / ', 1)]
            else:
                source, name = '古谱', head
            cur = {'source': source, 'name': name, 'lines': []}
            sections.append(cur)
        elif cur is not None:
            cur['lines'].append(line)
    return sections


def fresh_engine():
    with redirect_stdout(io.StringIO()):
        g = ChineseChess()
    for attr in ('use_pro_book', 'use_opening_book', 'use_classic_book', 'use_endgame_book'):
        setattr(g, attr, False)
    return g


def convert_section(sec):
    tokens = extract_moves('\n'.join(sec['lines']))
    g = fresh_engine()
    ucis = []
    errors = []
    for idx, cn in enumerate(tokens, 1):
        mv = cn_to_move(g.board, cn, g.get_all_legal_moves())
        if mv is None:
            errors.append({'ply': idx, 'move': cn})
            break
        ucis.append(ProOpeningBook.engine_to_uci(mv))
        g.make_move(*mv, track_check=False)
    return ucis, errors, len(tokens)


def slug(text):
    s = re.sub(r'[^0-9A-Za-z\u4e00-\u9fff]+', '_', text).strip('_')
    return s[:60]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('raw')
    ap.add_argument('--out', default=os.path.join(ROOT, 'data', 'classic_book.json'))
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--max-games', type=int, default=0)
    args = ap.parse_args()

    with open(args.raw, encoding='utf-8') as f:
        sections = parse_sections(f.read())
    if args.max_games:
        sections = sections[:args.max_games]

    good, bad = [], []
    for sec in sections:
        ucis, errors, n_tokens = convert_section(sec)
        label = f"{sec['source']}《{sec['name']}》"
        if errors:
            bad.append({'label': label, 'tokens': n_tokens, 'converted': len(ucis),
                        'errors': errors})
            print(f'[FAIL] {label}: 第{errors[0]["ply"]}手 {errors[0]["move"]} '
                  f'(已转{len(ucis)}/{n_tokens})', flush=True)
        else:
            good.append({'source': sec['source'], 'name': sec['name'], 'moves': ucis})
            print(f'[OK]   {label}: {len(ucis)} 手', flush=True)

    print(f'\n合计: {len(good)} 局成功 / {len(bad)} 局失败 '
          f'/ 成功局共 {sum(len(x["moves"]) for x in good)} 手')
    if bad:
        report = os.path.splitext(args.out)[0] + '_import_errors.json'
        with open(report, 'w', encoding='utf-8') as f:
            json.dump(bad, f, ensure_ascii=False, indent=2)
        print('失败明细:', report)

    if args.dry_run or not good:
        return

    book = ClassicBook(path=args.out)
    # 新导入的整局若覆盖已有较短种子局，删掉旧局，避免同谱重复计权
    for item in good:
        moves = tuple(item['moves'])
        book.lines = [l for l in book.lines
                      if tuple(l.get('moves', [])) != moves[:len(l.get('moves', []))]]
    book._rebuild()
    existing = {l.get('id') for l in book.lines}
    added = 0
    for item in good:
        line_id = f"g_{slug(item['name'])}"
        if line_id in existing:
            continue
        book.add_line(item['source'], item['name'], item['moves'],
                      result='红胜', tags={'type': '全局', 'origin': '中文着法导入'},
                      weight=10, line_id=line_id)
        existing.add(line_id)
        added += 1
    if added:
        book.save(args.out)
    print(f'合并 {added} 局 -> {args.out}')
    print(json.dumps(book.get_stats(), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
