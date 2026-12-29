"""Check the Git index for accidental inclusion of local data. Run before pushing."""

import ast
import re
import subprocess
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = {
    "examples/evidence/capacitor/matrix.csv",
    "examples/evidence/box/convergence.EMConvData",
    "examples/evidence/box/native.csv",
    "examples/evidence/box/native.eig",
    "examples/evidence/response/report.csv",
}
RUN_FILES = {
    "heartbeat.json", "telemetry.jsonl", "finished.json", "owner.json", "manifest.json",
    "request.json", "state.json", "final.json", "final.md", "report.json", "report.md",
    "resume.json", "diagnostics.json", "inventory.json", "result.json", "events.jsonl",
    "environment.json", "job.json", "plan.json", "receipt.json", "process.pid.json",
    "submit.json", "watch.json", "observer.json", "verdict.json",
}
LOCAL = re.compile(
    r"(?i)(?<![\w])(?:[a-z]:[\\/]|~[\\/]|file:/{2}|\\\\[\w.-]+[\\/])"
    r"|(?<![\w/])/(?:home|users|mnt|volumes|root|private|tmp|opt|var|srv|media|etc|data|work|projects)/"
    r"|[\w.+-]+@[\w.-]+\.[a-z]{2,}\b"
)


def inspect_file(name, data):
    path = PurePosixPath(name)
    lower = path.name.lower()
    if any(part.lower() in {"jobs", "reviews", "runs", "scratch", ".ssh", ".aws"} or
           part.lower().endswith((".aedtresults", ".aedb", ".batchinfo")) for part in path.parts):
        return "private directory"
    if (lower.startswith(".env") or (lower in RUN_FILES and name != "examples/report.json")
            or lower.startswith(".receipt-")
            or lower.endswith(("-submit.json", "-watch.json", ".session.json", ".permit.json", ".ndjson"))
            or re.search(r"\.(sqlite3?|db)(?:-.*)?$", lower)):
        return "local record"
    if name not in FIXTURES and (
        name.startswith("examples/evidence/") or path.suffix.lower() in {
            ".aedt", ".aedtz", ".asol", ".g3derr", ".emconvdata", ".eig", ".profile", ".csv",
            ".log", ".jsonl", ".key", ".pem", ".pfx", ".p12", ".whl", ".gz", ".zip", ".pyc",
        }
    ):
        return "unexpected data file"
    if b"\0" in data:
        return "binary file"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "non-UTF-8 file"
    if LOCAL.search(name) or LOCAL.search(text):
        return "local path or email address"
    if path.suffix == ".py":
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return "invalid Python"
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
                value = node.value if isinstance(node.value, str) else node.value.decode("utf-8", "replace")
                if LOCAL.search(value) or re.match(r"^/[^/\s]+/", value):
                    return "local identifier in Python literal"
    return None


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def main():
    records = git("ls-files", "--stage", "-z").split(b"\0")[:-1]
    if not records:
        raise SystemExit("No tracked files to review")
    failures = 0
    for index, record in enumerate(records, start=1):
        header, raw_name = record.split(b"\t", 1)
        mode, blob, stage = header.decode("ascii").split()
        if mode not in {"100644", "100755"} or stage != "0":
            reason = "link or unresolved merge"
        else:
            reason = inspect_file(raw_name.decode("utf-8"), git("cat-file", "blob", blob))
        if reason:
            # Avoid copying a sensitive name or source line into CI logs.
            print(f"Index entry {index} requires review ({reason})")
            failures += 1
    if failures:
        raise SystemExit("Inspect the corresponding entries in git ls-files locally before pushing")
    print(f"Reviewed {len(records)} tracked files for local data patterns")


if __name__ == "__main__":
    main()
