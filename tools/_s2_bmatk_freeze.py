"""BMATK compile-and-freeze: hash pyx/pyd/c, gated copy, provenance JSON."""
import os
import sys
import json
import hashlib
import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'tools', '_s2_bmatk_freeze.out')
_fh = open(OUT, 'w', encoding='ascii', errors='replace')


def emit(msg):
    line = str(msg).encode('ascii', 'replace').decode('ascii')
    print(line)
    _fh.write(line + '\n')
    _fh.flush()
    sys.stdout.flush()


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def main():
    stem = 'mini_chess_cy_s2_bmatk'
    sdir = os.path.join(ROOT, 'exp_bb', 's2')
    pyx = os.path.join(sdir, stem + '.pyx')
    pyd = os.path.join(sdir, stem + '.cp312-win_amd64.pyd')
    csrc = os.path.join(sdir, stem + '.c')
    emit('=== BMATK FREEZE ===')
    for p in (pyx, pyd, csrc):
        if not os.path.isfile(p):
            emit('MISSING %s' % p)
            return 1
    hp, hd, hc = sha256(pyx), sha256(pyd), sha256(csrc)
    emit('pyx sha256=%s' % hp)
    emit('pyd sha256=%s' % hd)
    emit('c   sha256=%s' % hc)
    frozen = pyd + '.gated' + hd[:8]
    with open(pyd, 'rb') as src, open(frozen, 'wb') as dst:
        dst.write(src.read())
    hf = sha256(frozen)
    emit('frozen=%s sha256=%s match=%s' % (os.path.basename(frozen), hf, hf == hd))
    prov = {
        'schema': 'cython-speed/0/S2-provenance',
        'candidate': stem,
        'created': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'pyd': {'file': 'exp_bb/s2/' + os.path.basename(pyd), 'sha256': hd,
                'sha8': hd[:8], 'frozen_copy': 'exp_bb/s2/' + os.path.basename(frozen),
                'frozen_copy_sha256': hf},
        'pyx': {'file': 'exp_bb/s2/' + os.path.basename(pyx), 'sha256': hp},
        'c_source': {'file': 'exp_bb/s2/' + os.path.basename(csrc), 'sha256': hc},
        'design': {
            'base': 'mini_chess_cy_s2_m2bc.pyx (pyd 45ba3026); renamed from m2atk at integration time',
            'change': 'replace set-based _build_attack_maps with 2xuint64-per-side '
                      '_build_bitmaps rebuilt from incremental _RO/_CO plus M2a '
                      'pregen tables; evaluate_threats/center_control read bits; '
                      'legacy set input still accepted',
            'quirks': '(a) flying-general extra squares preserved via _CO mask; '
                      '(b) own-piece targets skipped as in _emit_*; '
                      'black pawn direction (-1,0)=up',
        },
        'note': 'single-target build_s2.bat; compile-and-freeze (R12b)',
    }
    jpath = os.path.join(ROOT, 'data', '_s2_provenance_bmatk.json')
    with open(jpath, 'w', encoding='utf-8') as fj:
        json.dump(prov, fj, indent=1, ensure_ascii=True)
    emit('provenance=%s' % jpath)
    emit('[OK] BMATK frozen')
    return 0


if __name__ == '__main__':
    try:
        rc = main()
    except BaseException:
        import traceback
        emit('EXCEPTION:\n' + traceback.format_exc())
        rc = 2
    _fh.close()
    sys.exit(rc)
