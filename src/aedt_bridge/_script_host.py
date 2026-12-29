"""Isolated interpreter entry point. Only run explicitly trusted local code."""
import importlib.metadata
import json
from pathlib import Path
import platform
import runpy
import sys


def environment():
    packages = {}
    for name in ("pyaedt", "psutil", "numpy", "grpcio"):
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue
    return dict(python=platform.python_version(), platform=platform.system(), packages=packages)


def main():
    sys.argv = sys.argv[1:]
    env = environment()
    (Path.cwd().parent / "environment.json").write_text(json.dumps(env, indent=2), encoding="utf-8")
    # Share this exact checkout's evidence helpers without inheriting PYTHONPATH.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main()
