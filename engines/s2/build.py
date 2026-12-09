#!/usr/bin/env python3
"""重建本目录的 R6 Cython 扩展（取代写死路径的 build_s2*.bat）。

用法::

    python engines/s2/build.py

先用当前解释器直接编译；如果找不到 MSVC 编译器，会自动尝试定位
Visual Studio 的 ``vcvarsall.bat`` 并在子 shell 里重试。也可在 VS 开发者命令
提示符里手动跑 ``python setup.py build_ext --inplace``。
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SETUP = os.path.join(HERE, 'setup.py')

_VCVARS_CANDIDATES = (
    r'C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvarsall.bat',
    r'C:\Program Files\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvarsall.bat',
    r'C:\Program Files (x86)\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvarsall.bat',
    r'C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvarsall.bat',
    r'C:\Program Files (x86)\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvarsall.bat',
    r'C:\Program Files\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvarsall.bat',
)


def _build(env=None):
    """跑一次 setup.py build_ext --inplace，返回 returncode。"""
    import shutil
    py = sys.executable or shutil.which('python') or 'python'
    return subprocess.call([py, SETUP, 'build_ext', '--inplace'], cwd=HERE, env=env)


def _vcvars():
    for path in _VCVARS_CANDIDATES:
        if os.path.isfile(path):
            return path
    for root in (r'C:\Program Files (x86)\Microsoft Visual Studio',
                 r'C:\Program Files\Microsoft Visual Studio'):
        if not os.path.isdir(root):
            continue
        for dirpath, _dirnames, _filenames in os.walk(root):
            if os.path.basename(dirpath) == 'Build' and dirpath.endswith('VC\\Auxiliary'):
                candidate = os.path.join(dirpath, 'vcvarsall.bat')
                if os.path.isfile(candidate):
                    return candidate
    return None


def main():
    print('[build] %s -> %s' % (sys.executable, os.path.join(HERE, 'mini_chess_cy_s2_r6*.so/.pyd')))
    rc = _build()
    if rc == 0:
        print('[OK] built')
        return 0
    vcvars = _vcvars()
    if not vcvars:
        print('[FAIL] build failed and no vcvarsall.bat found; run inside a VS '
              'developer prompt instead: python setup.py build_ext --inplace', file=sys.stderr)
        return rc
    print('[build] retrying under MSVC environment: %s' % vcvars)
    py = sys.executable or 'python'
    cmd = 'call "%s" x64 >nul 2>&1 && "%s" "%s" build_ext --inplace' % (vcvars, py, SETUP)
    rc = subprocess.call(['cmd', '/c', cmd], cwd=HERE)
    if rc == 0:
        print('[OK] built')
    else:
        print('[FAIL] build failed (rc=%s)' % rc, file=sys.stderr)
    return rc


if __name__ == '__main__':
    sys.exit(main())