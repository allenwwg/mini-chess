#!/usr/bin/env python3
"""
Check if all prerequisites are installed for running the chess server
"""

import sys

if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(errors='replace')
    except (ValueError, OSError):
        pass

def check_python_version():
    """Check Python version"""
    version = sys.version_info
    print(f"Python version: {version.major}.{version.minor}.{version.micro}")
    if version.major >= 3 and version.minor >= 7:
        print("✓ Python version is OK (3.7+)")
        return True
    else:
        print("✗ Python version too old. Need 3.7+")
        return False

def check_module(module_name, package_name=None):
    """Check if a module is installed"""
    if package_name is None:
        package_name = module_name

    try:
        __import__(module_name)
        print(f"✓ {package_name} is installed")
        return True
    except ImportError:
        print(f"✗ {package_name} is NOT installed")
        print(f"  Install with: pip install {package_name}")
        return False

def check_optional_modules(modules):
    """Optional extras: report only, never a hard failure."""
    print("Checking optional packages:")
    for module_name, pip_name in modules:
        try:
            __import__(module_name)
            print(f"  (ok)   {pip_name}")
        except ImportError:
            print(f"  (miss) {pip_name}  -- pip install {pip_name}")
    print()


def check_engines():
    """每个引擎变体能否 import（对应 CHESS_ENGINE 的取值）。

    只有 `py` 是必选的；`cy` / `evalinc` 需要先编译，缺失时给出编译命令。
    """
    import importlib

    try:
        import engine_registry as ER
    except ImportError:
        print("engine_registry.py not found - cannot check engines.")
        return False

    print("Checking engine variants (CHESS_ENGINE):")
    ok = True
    build_hint = {'cy': 'cython', 'evalinc': 'r6'}
    for engine_id in ER.ENGINE_IDS:
        spec = ER.ENGINES[engine_id]
        extra = ER.extra_path(engine_id)
        if extra and extra not in sys.path:
            sys.path.insert(0, extra)
        try:
            importlib.import_module(spec['module'])
            print(f"  (ok)   {engine_id:<8} {spec['module']}")
        except Exception as exc:
            ok = ok and engine_id == 'py'
            print(f"  (miss) {engine_id:<8} {spec['module']}: {exc}")
            hint = build_hint.get(engine_id)
            if hint:
                print(f"           build it with: python scripts/build.py {hint}")
    print()
    return ok


def main():
    print("=" * 60)
    print("Checking Prerequisites for Chinese Chess Server")
    print("=" * 60)

    results = []

    # Check Python version
    results.append(check_python_version())
    print()

    # Check required modules
    print("Checking required Python packages:")
    results.append(check_module('flask', 'flask'))
    results.append(check_module('flask_cors', 'flask-cors'))
    print()

    # Check chess engine files
    print("Checking required files:")
    import os

    required_files = [
        'mini_chess.py',
        'chess_server.py',
        'index.html'
    ]

    for filename in required_files:
        if os.path.exists(filename):
            print(f"✓ {filename} exists")
            results.append(True)
        else:
            print(f"✗ {filename} is MISSING")
            results.append(False)
    print()

    # 引擎变体：py 必选，cy / evalinc 需先编译
    results.append(check_engines())

    check_optional_modules([
        ('pytest', 'pytest'),
        ('requests', 'requests'),
        ('Cython', 'Cython'),
    ])

    print()
    print("=" * 60)

    if all(results):
        print("✓ All prerequisites are satisfied!")
        print("\nYou can now run:")
        print("  python chess_server.py")
        print("\nThen open index.html in your browser")
        return 0
    else:
        print("✗ Some prerequisites are missing")
        print("\nInstall missing packages with:")
        print("  pip install flask flask-cors")
        return 1

if __name__ == '__main__':
    sys.exit(main())
