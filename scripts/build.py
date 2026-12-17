#!/usr/bin/env python3
"""统一构建入口 —— 取代散落在根目录/实验目录里的各个 build_*.bat。

所有路径都相对本文件解析，因此可以在任意目录调用：

    python scripts/build.py cython        # 生产 Cython 扩展 mini_chess_cy(_base)
    python scripts/build.py r6            # engines/s2 的 R6 引擎扩展
    python scripts/build.py s2 <module>   # exp_bb/s2 里的某个候选扩展
    python scripts/build.py egtb          # C++ 残局库探测程序
    python scripts/build.py wasm          # WASM 引擎（需 zig 工具链）
    python scripts/build.py all           # cython + r6 + egtb

MSVC：脚本会自动定位 ``vcvarsall.bat`` 并在子 shell 里调用；若已在 VS 开发者
命令提示符里，直接透传即可（不会重复包一层）。

历史备注：根目录 ``build_cython.bat`` 与 ``setup_cython.py`` 被
``tools/_bb_common.py`` 的 ``PROD_HASHES`` 冻结（生产文件哈希门禁），内容不做
改动；本脚本的 ``cython`` 目标只是**调用**它们，不改写。
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

_VCVARS_CANDIDATES = (
    r'C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvarsall.bat',
    r'C:\Program Files\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvarsall.bat',
    r'C:\Program Files (x86)\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvarsall.bat',
    r'C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvarsall.bat',
    r'C:\Program Files (x86)\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvarsall.bat',
    r'C:\Program Files\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvarsall.bat',
    r'C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvarsall.bat',
    r'C:\Program Files\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvarsall.bat',
)

_EGTB_SOURCES = (
    'Egtb.cpp', 'EgtbBoard.cpp', 'EgtbDb.cpp', 'EgtbFile.cpp',
    'EgtbKey.cpp', 'EgtbLookup.cpp', 'probe_cli.cpp',
)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _find_vcvars():
    for path in _VCVARS_CANDIDATES:
        if os.path.isfile(path):
            return path
    for base in (r'C:\Program Files (x86)\Microsoft Visual Studio',
                 r'C:\Program Files\Microsoft Visual Studio'):
        for year in ('2022', '2019'):
            edition_dir = os.path.join(base, year)
            if not os.path.isdir(edition_dir):
                continue
            for edition in os.listdir(edition_dir):
                candidate = os.path.join(edition_dir, edition, 'VC',
                                         'Auxiliary', 'Build', 'vcvarsall.bat')
                if os.path.isfile(candidate):
                    return candidate
    return None


def _python():
    return sys.executable or shutil.which('python') or 'python'


def _run(argv, cwd, msvc=False):
    """在 cwd 下跑 argv。

    ``msvc=True`` 时额外套一层 ``vcvarsall.bat``（给 cl/link/cythonize 用）。
    已经处在 VS 开发者命令提示符里时，vcvars 是幂等的，重复调用无副作用。
    """
    argv = list(argv)
    quoted = subprocess.list2cmdline(argv)
    if msvc:
        vcvars = _find_vcvars()
        if vcvars:
            cmd = 'call "%s" x64 >nul 2>&1 && %s' % (vcvars, quoted)
            print('[run] msvc: %s' % quoted)
            return subprocess.call(cmd, cwd=cwd, shell=True)
        print('[run] msvc not found, running raw (will likely fail): %s' % quoted)
    else:
        print('[run] %s' % quoted)
    return subprocess.call(argv, cwd=cwd)


def _fail(msg):
    print('[FAIL] %s' % msg, file=sys.stderr)
    return 1


# --------------------------------------------------------------------------- #
# targets
# --------------------------------------------------------------------------- #
def build_cython():
    """生产 Cython 扩展（mini_chess_cy_base + mini_chess_cy）。"""
    setup_py = os.path.join(ROOT, 'setup_cython.py')
    if not os.path.isfile(setup_py):
        return _fail('missing %s' % setup_py)
    rc = _run([_python(), setup_py, 'build_ext', '--inplace'], ROOT, msvc=True)
    if rc:
        return _fail('cython build failed (rc=%s)' % rc)
    print('[OK] mini_chess_cy / mini_chess_cy_base built')
    return 0


def build_r6():
    """engines/s2 的 R6 引擎扩展。"""
    build_py = os.path.join(ROOT, 'engines', 's2', 'build.py')
    if not os.path.isfile(build_py):
        return _fail('missing %s' % build_py)
    rc = _run([_python(), build_py], ROOT)
    if rc:
        return _fail('r6 build failed (rc=%s)' % rc)
    print('[OK] mini_chess_cy_s2_r6 built')
    return 0


def build_s2(module):
    """exp_bb/s2 里的实验候选扩展（沿用原 build_s2.bat 的落点）。"""
    setup_py = os.path.join(ROOT, 'exp_bb', 's2', 'setup_s2.py')
    target_dir = os.path.join(ROOT, 'exp_bb', 's2')
    if not os.path.isfile(setup_py):
        return _fail('missing %s' % setup_py)
    pyx = os.path.join(target_dir, module + '.pyx')
    if not os.path.isfile(pyx):
        return _fail('no source %s.pyx in exp_bb/s2' % module)
    rc = _run([_python(), setup_py, module, 'build_ext', '--inplace'], target_dir,
              msvc=True)
    if rc:
        return _fail('s2 build failed (rc=%s)' % rc)
    print('[OK] %s built' % module)
    return 0


def build_egtb():
    """C++ 残局库探测程序（替代原 build_egtb.bat）。"""
    src = os.path.join(ROOT, 'egtb_src')
    out = os.path.join(ROOT, 'egtb_build')
    if not os.path.isdir(src):
        return _fail('missing egtb_src/')
    os.makedirs(out, exist_ok=True)
    for name in os.listdir(out):
        if name.endswith(('.obj', '.exe', '.log')):
            try:
                os.remove(os.path.join(out, name))
            except OSError:
                pass

    lzma_inc = r'/I..\egtb_src\lzma'
    steps = [
        ('[1/3] lzma', ['cl', '/c', '/O2'] + [lzma_inc] +
         [os.path.join('..', 'egtb_src', 'lzma', 'LzmaDec.c')], 'LzmaDec.obj'),
    ]
    cpp = [os.path.join('..', 'egtb_src', s) for s in _EGTB_SOURCES]
    incs = ['/I..\\egtb_src', r'/I..\egtb_src\lzma']
    steps.append(('[2/3] egtb', ['cl', '/c', '/O2', '/std:c++14', '/EHsc',
                                 '/FIcassert', '/FIcctype', '/FIcstdio'] + incs + cpp,
                  'probe_cli.obj'))
    steps.append(('[3/3] link', ['link', '/OUT:egtb_probe.exe', '*.obj'], 'egtb_probe.exe'))

    for label, argv, expect in steps:
        print(label)
        rc = _run(argv, out, msvc=True)
        if rc or not os.path.isfile(os.path.join(out, expect)):
            log = os.path.join(out, 'build.log')
            if os.path.isfile(log):
                with open(log, 'r', encoding='utf-8', errors='replace') as fh:
                    print(fh.read()[-4000:])
            return _fail('%s failed' % label)
    print('[OK] egtb_probe.exe built in egtb_build/')
    return 0


WASM_MANIFEST_FILES = ('xq.wasm', 'xq_r6core.wasm', 'books_pro.bin')


def write_wasm_manifest():
    """刷新 wasm/manifest.json 的哈希：浏览器据此判断本地缓存是否仍是最新。"""
    wasm_dir = os.path.join(ROOT, 'wasm')
    files = {}
    for name in WASM_MANIFEST_FILES:
        path = os.path.join(wasm_dir, name)
        if not os.path.isfile(path):
            return _fail('missing wasm/%s (cannot refresh manifest)' % name)
        with open(path, 'rb') as f:
            files[name] = hashlib.sha256(f.read()).hexdigest()
    manifest_path = os.path.join(wasm_dir, 'manifest.json')
    with open(manifest_path, 'w', encoding='utf-8') as f:
        json.dump({'version': 1, 'files': files}, f, indent=2, sort_keys=True)
        f.write('\n')
    print('[OK] wasm/manifest.json refreshed (%d files)' % len(files))
    return 0


def build_wasm():
    """WASM 引擎（需要仓库内的 zig 工具链，或 PATH 里的 zig）。"""
    wasm_dir = os.path.join(ROOT, 'wasm')
    zig = os.path.join(wasm_dir, 'tools', 'zig-x86_64-windows-0.14.1', 'zig.exe')
    if not os.path.isfile(zig):
        zig = shutil.which('zig')
        if not zig:
            return _fail('zig not found; put zig 0.14.1 under wasm/tools/ or add zig to PATH')
    flags = ['-target', 'wasm32-freestanding', '-O3', '-nostdlib',
             '-Wl,--no-entry', '-Wl,--export-memory', '-Wl,--initial-memory=67108864']
    for src, dst in (('xq.c', 'xq.wasm'), ('xq_r6core.c', 'xq_r6core.wasm')):
        if not os.path.isfile(os.path.join(wasm_dir, src)):
            return _fail('missing wasm/%s' % src)
        rc = _run([zig, 'cc'] + flags + [src, '-o', dst], wasm_dir)
        if rc:
            return _fail('wasm build failed for %s' % src)
    print('[OK] xq.wasm / xq_r6core.wasm built')
    return write_wasm_manifest()


TARGETS = {
    'cython': (build_cython, ()),
    'r6': (build_r6, ()),
    's2': (build_s2, ()),
    'egtb': (build_egtb, ()),
    'wasm': (build_wasm, ()),
    'manifest': (write_wasm_manifest, ()),
}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='统一构建入口',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='可用目标: %s' % ', '.join(sorted(TARGETS)) + ', all')
    parser.add_argument('target', choices=sorted(TARGETS) + ['all'],
                        help='要构建的目标')
    parser.add_argument('module', nargs='?', default=None,
                        help="s2 目标的模块名，如 mini_chess_cy_s2_m2a")
    args = parser.parse_args(argv)

    if args.target == 'all':
        rc = 0
        for name in ('cython', 'r6', 'egtb'):
            print('=' * 60)
            print('== build %s' % name)
            rc |= TARGETS[name][0]()
        return rc

    func = TARGETS[args.target][0]
    if args.target == 's2':
        if not args.module:
            return _fail('s2 needs a module name, e.g. build.py s2 mini_chess_cy_s2_m2a')
        return func(args.module)
    return func()


if __name__ == '__main__':
    sys.exit(main())