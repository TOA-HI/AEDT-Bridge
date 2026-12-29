"""Private detached observer entry point."""
from pathlib import Path
import sys

from .watchdog import _run


if __name__ == "__main__":
    _run(Path(sys.argv[1]))
