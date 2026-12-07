"""Generate wasm/books_pro.bin from data/book_tree.json (pro opening book).

Format (all little-endian):
    'XQPB' magic (4 bytes) + u32 record_count
    per record:
        u8 ply
        u8 candidate_count
        u16 packed history[ply]            (from game start, red's first move first)
        repeat candidate_count times:
            u16 packed move
            u16 weight

A record's history is the move sequence that REACHES the position (the key of
book_tree.json), i.e. the prefix from game start. The JS side builds a Map
keyed by (ply + packed-history hex) and looks up the exact prefix.

Source: data/book_tree.json (51,101 positions / 72,818 variations / depth 23),
converted from Eleeye BOOK.DAT via xiangqi-pikafish-web book_tree.json.
Coordinate convention matches pro_opening_book.py: UCI "b2e2" -> (2,1,2,4).
"""
import json
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / 'data' / 'book_tree.json'
DST = Path(__file__).with_name('books_pro.bin')


def uci_to_packed(uci):
    """'b2e2' -> packed u16 sr|sc<<4|er<<8|ec<<12 (same as books.h / xq.js)."""
    sr = int(uci[1])
    sc = ord(uci[0].lower()) - ord('a')
    er = int(uci[3])
    ec = ord(uci[2].lower()) - ord('a')
    if not (0 <= sr < 10 and 0 <= sc < 9 and 0 <= er < 10 and 0 <= ec < 9):
        raise ValueError('bad uci: ' + uci)
    return sr | (sc << 4) | (er << 8) | (ec << 12)


def main():
    book = json.loads(SRC.read_text(encoding='utf-8'))
    out = bytearray(b'XQPB')
    out += struct.pack('<I', len(book))
    max_ply = max_cands = max_weight = 0
    total_hist = 0
    skipped = 0

    for key, moves in book.items():
        ucis = key.split() if key.strip() else []
        hist = [uci_to_packed(u) for u in ucis]
        cands = []
        for uci, weight in moves.items():
            w = int(weight)
            if w <= 0:
                continue
            if w > 0xffff:
                raise ValueError('weight > u16: ' + key + ' ' + uci)
            cands.append((uci_to_packed(uci), w))
        if not cands:
            skipped += 1
            continue
        ply = len(hist)
        if ply > 0xff or len(cands) > 0xff:
            raise ValueError('record field overflow: ' + key)
        out.append(ply)
        out.append(len(cands))
        for h in hist:
            out += struct.pack('<H', h)
        for mv, w in cands:
            out += struct.pack('<HH', mv, w)
        max_ply = max(max_ply, ply)
        max_cands = max(max_cands, len(cands))
        max_weight = max(max_weight, max(w for _, w in cands))
        total_hist += ply

    DST.write_bytes(out)
    print('wrote %s: %d records, %d bytes (%.2f MB)' %
          (DST.name, len(book) - skipped, len(out), len(out) / 1048576.0))
    print('max_ply=%d max_cands=%d max_weight=%d avg_ply=%.2f skipped=%d' %
          (max_ply, max_cands, max_weight,
           total_hist / max(1, len(book) - skipped), skipped))


if __name__ == '__main__':
    main()
