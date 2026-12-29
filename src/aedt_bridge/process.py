"""Host discovery and process supervision for the native batch backend."""
import os
import json
import time
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys

from .errors import BridgeError, require
from ._script_host import environment


def discover():
    name = "ansysedt.exe" if os.name == "nt" else "ansysedt"
    found = {}
    for key, value in sorted(os.environ.items(), reverse=True):
        if re.fullmatch(r"ANSYSEM_ROOT\d{3}", key):
            path = Path(value) / name
            if path.is_file():
                found[key] = str(path.resolve())
    on_path = shutil.which(name)
    if on_path:
        found["PATH"] = str(Path(on_path).resolve())
    return {"platform": sys.platform, "python": sys.version.split()[0], "executables": found,
            "interpreter": sys.executable, "packages": environment()["packages"],
            "pyaedt_import": "from ansys.aedt.core import Hfss",
            "scope": "Current interpreter metadata only. Imports and licenses are untested."}


def resolve_exe(executable):
    if not executable:
        choices = set(discover()["executables"].values())
        require(len(choices) == 1, "Pass --exe when zero or multiple installs are found",
                "select_executable")
        executable = choices.pop()
    path = Path(executable).resolve()
    require(path.is_file() and os.access(path, os.X_OK)
            and path.name.lower() in {"ansysedt", "ansysedt.exe"},
            "Expected an executable ansysedt or ansysedt.exe", "select_executable")
    return str(path)


def _stop(child):
    if child.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"],
                       capture_output=True, check=False)
    else:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if child.poll() is None:
        child.kill()
    child.wait()


def launch(argv, cwd, log, timeout, *, receipt=None):
    kwargs = ({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt"
              else {"start_new_session": True})
    with log.open("xb") as stream:
        proc = subprocess.Popen(argv, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, **kwargs)
        try:
            # Monitoring metadata is advisory. A write failure must not end a solve.
            try:
                log.with_suffix(".pid.json").write_text(
                    json.dumps({"pid": proc.pid, "started": time.time()}), encoding="utf-8")
            except OSError:
                pass
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            _stop(proc)
            raise BridgeError("timeout", f"Process exceeded {timeout}s",
                              "Inspect process logs and any remaining solver children.") from exc
        except BaseException:
            _stop(proc)
            raise
    if receipt is not None:
        receipt["exit_code"] = code
    with log.open(encoding="utf-8", errors="replace") as stream:
        error = license_error = None
        for line in stream:
            if re.search(r"\[(?:error|fatal)\]", line, re.I):
                error = line.strip()[:500]
            if re.search(r"licensed number of users already reached|no licenses available|"
                         r"all licenses (?:are )?in use|license checkout failed", line, re.I):
                license_error = line.strip()[:500]
    if license_error and (code or error):
        raise BridgeError("license_unavailable", license_error, "Check the AEDT license pool.")
    if code or error:
        raise BridgeError("script_failed" if receipt is not None else "aedt_failed", error or f"Exit code {code}",
                          "Review process.log, exception.txt and AEDT batch logs.")
