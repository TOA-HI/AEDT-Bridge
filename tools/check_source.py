"""Review the staged source tree without printing potentially sensitive values."""
import ast
import json
import re
import subprocess
import unicodedata
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 1024 * 1024
JSON_FILES = {
    "src/aedt_bridge/job.schema.json", "examples/box_mesh.json", "examples/cavity.json",
    "examples/inspect.json", "examples/offline.json", "examples/q3d.json", "examples/report.json",
}
RUN_FILES = {
    "heartbeat.json", "telemetry.jsonl", "finished.json", "owner.json", "manifest.json",
    "request.json", "state.json", "final.json", "final.md", "report.json", "report.md",
    "resume.json", "diagnostics.json", "inventory.json", "result.json", "events.jsonl",
    "environment.json", "job.json", "plan.json", "receipt.json", "process.pid.json",
    "submit.json", "watch.json", "observer.json", "verdict.json",
}
LOCAL = re.compile(
    r"(?i)(?<!\w)(?:[a-z]:[\\/]|~[\\/]|file:/{2}|\\\\[\w.-]+[\\/])"
    r"|(?<![\w/])/(?:home|users|mnt|volumes|root|private|tmp|opt|var|srv|media|etc|data|work|projects)/"
    r"|[\w.+-]+@[\w.-]+\.[a-z]{2,}\b"
    r"|(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])"
    r"|\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b"
)
CREDENTIAL = re.compile(
    r"(?i)-----BEGIN [A-Z ]*PRIVATE KEY|https?://[^/\s@]+@"
    r"|(?:gh[pousr]_|github_pat_|sk-)[\w-]{16,}"
    r"|\bbearer\s+[a-z0-9._~+/=-]{12,}"
    r"""|\b(?:password|passwd|api[_-]?key|(?:access|auth|refresh)[_-]?token|client[_-]?secret|license_file)\b["']?\s*[:=]\s*["']?[a-z0-9_./@+-]{8,}"""
)
# Keep documentation about the interface. Do not publish a run's measured output.
MEASUREMENTS = re.compile(
    r"(?i)(?<![\w.])\d+(?:\.\d+)?(?:e[-+]?\d+)?\s*(?:(?:[gmk]?hz|ff|tetrahedra|heartbeats)\b|%)"
    r"|(?m:^\s*(?:PassNo=|MaxDeltaFreq\(|\+\d+s\s+(?:watch|listener|worker)\b))"
    r"|Traceback \(most recent call last\)|\b(?:worker|listener|watchdog) PID\s+\d+"
)


def inspect_text(text):
    text = unicodedata.normalize("NFKC", text)
    if LOCAL.search(text):
        return "local path, address or identifier"
    if CREDENTIAL.search(text):
        return "possible credential"
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\u202a-\u202e\u2066-\u2069]", text):
        return "non-printing character"


def inspect_content(name, data):
    if len(data) > MAX_BYTES:
        return "oversize file"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "non-UTF-8 file"
    reason = inspect_text(name) or inspect_text(text)
    if reason:
        return reason
    try:
        if name.endswith(".py"):
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
                    value = node.value
                    if isinstance(value, bytes):
                        value = value.decode("utf-8", "replace")
                    if LOCAL.search(value) or CREDENTIAL.search(value) or re.match(r"^/[^/\s]+/", value):
                        return "sensitive Python literal"
        if name.endswith(".json"):
            decoded = json.dumps(json.loads(text), ensure_ascii=False)
            if inspect_text(decoded):
                return "sensitive JSON value"
    except (ValueError, SyntaxError, RecursionError):
        return "invalid source"
    return None


def inspect_file(name, data):
    path = PurePosixPath(name)
    lower = path.name.lower()
    if (not path.parts or path.is_absolute() or path.as_posix() != name or "\\" in name
            or not re.fullmatch(r"[A-Za-z0-9_./-]+", name)):
        return "unexpected path"
    if len(path.parts) > 1 and path.parts[0] not in {
        ".github", "docs", "examples", "skills", "src", "tests", "tools",
    }:
        return "unexpected directory"
    if any(part.lower() in {"jobs", "reviews", "runs", "scratch", "evidence", "validation",
                            "artifacts", "local", "private", ".ssh", ".aws", ".git", ".."} or
           part.lower().endswith((".aedtresults", ".aedb", ".batchinfo")) for part in path.parts):
        return "private directory"
    if (lower.startswith((".env", ".receipt-")) or (lower in RUN_FILES and name != "examples/report.json")
            or lower.endswith(("-submit.json", "-watch.json", ".session.json", ".permit.json"))):
        return "local record"
    fixture = path.parent.as_posix() == "tests/fixtures" and path.suffix == ".json"
    if not fixture and name not in JSON_FILES and name not in {
        "LICENSE", "MANIFEST.in", "pyproject.toml", ".gitignore", ".gitattributes",
    } and path.suffix not in {".md", ".py", ".yml", ".yaml"}:
        return "unexpected file type"
    reason = inspect_content(name, data)
    if reason:
        return reason
    if fixture and re.search(
        r'"(?:job_id|watch_id|session_id|owner_pid|worker_pid|heartbeat|host_name|machine_id)"\s*:',
        json.dumps(json.loads(data), ensure_ascii=False), re.I,
    ):
        return "run record in test fixture"
    if name.endswith(".md") and MEASUREMENTS.search(data.decode("utf-8")):
        return "run measurements in documentation"
    return None


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=ROOT)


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
            try:
                name = raw_name.decode("utf-8")
            except UnicodeDecodeError:
                reason = "invalid filename"
            else:
                if int(git("cat-file", "-s", blob)) > MAX_BYTES:
                    reason = "oversize file"
                else:
                    reason = inspect_file(name, git("cat-file", "blob", blob))
        if reason:
            # Avoid copying a sensitive name or source line into CI logs.
            print(f"Index entry {index} requires review ({reason})")
            failures += 1
    if failures:
        raise SystemExit("Inspect the corresponding entries in git ls-files locally before pushing")
    print(f"Reviewed {len(records)} tracked files for local data patterns")


if __name__ == "__main__":
    main()
