"""Keep test directories alive until the real detached children release their logs."""
from contextlib import contextmanager
from unittest.mock import patch

from aedt_bridge.supervisor import _launch_detached


@contextmanager
def track_children(case):
    """Register waits after the temporary directory so they run first on cleanup."""
    def launch(*args, **kwargs):
        child = _launch_detached(*args, **kwargs)
        # A terminal receipt can be visible while Windows still holds the log open.
        case.addCleanup(child.wait, timeout=45)
        return child

    with patch("aedt_bridge.supervisor._launch_detached", launch), \
         patch("aedt_bridge.watchdog._launch_detached", launch):
        yield
