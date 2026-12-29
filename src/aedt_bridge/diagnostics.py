"""Read-only warning and progress summaries for native AEDT run directories."""
import hashlib
import json
import math
from collections import Counter
from pathlib import Path
import re

from .errors import require
from .saved_settings import read_settings


def _category(line):
    value = line.lower()
    if value.lstrip().startswith("raise "):
        return None
    if re.search(r"\b(?:poor|bad|low.quality|degenerate|sliver|distorted|high aspect ratio)\b", value) and not re.search(
            r"\b(?:no|zero|0) (?:poor|bad|degenerate|sliver|distorted)\b", value):
        if re.search(r"tetrahed|\btets?\b|mesh|elements?", value):
            return "mesh_quality"
    if re.search(r"did not converge|fail(?:ed|ure) to converge|not converged|"
                 r"convergence (?:criteria|target).*not (?:met|reached)|"
                 r"(?:maximum|max)\s+(?:number of )?(?:adaptive )?passes.*reached", value):
        return "convergence"
    if "unknown setup " in value:
        return "missing_setup"
    if "syntaxerror:" in value:
        return "script_syntax"
    if re.search(r"\[(?:error|fatal)\]|^\s*(?:pyaedt )?(?:error|fatal|valueerror|runtimeerror):", value):
        return "solver_error"
    if re.search(r"\[warn(?:ing)?\]|^\s*(?:pyaedt )?warning\b", value):
        return "solver_warning"
    return None


def _trace(path):
    data = path.read_text(errors="replace")
    flags = re.findall(r"(?m)^\s*IsConverged=(true|false)\s*$", data)
    blocks = re.findall(r"\$begin 'QuantityValues'(.*?)\$end 'QuantityValues'", data, re.S)
    history = []
    for block in blocks:
        record = {}
        for key, pattern in (("pass", r"PassNo=(\d+)"), ("tetrahedra", r"SolvedElements\(([^,]+),"),
                             ("delta_pct", r"MaxDeltaFreq\(([^,]+),")):
            match = re.search(pattern, block)
            if match:
                try:
                    value = float(match[1])
                    if math.isfinite(value):
                        record[key] = value if key == "delta_pct" else int(value)
                except ValueError:
                    pass
        history.append(record)
    result = {"converged": flags[0] == "true" if len(flags) == 1 else None,
              "pass_count": len(history), "last_passes": history[-3:]}
    for key, field in (("target_pct", "ConvTarget"), ("required_consecutive", "ConvTargetConsecPasses"),
                       ("pass_limit", "MaxPasses"), ("min_passes", "MinPasses")):
        m = re.search(r"\b" + field + r"='([^']+)'", data)
        if m:
            try:
                v = float(m[1])
                if math.isfinite(v):
                    result[key] = v
            except ValueError:
                pass
    return result


def _mesh_records(path, rel, add):
    """Read flagged elements only. AEDT's generic tooltip is not an observation."""
    title, pending = "", None
    counts, passes = Counter(), Counter()
    versions = set()
    with path.open(encoding="utf-8-sig", errors="replace") as stream:
        for i, raw in enumerate(stream, 1):
            line = raw.strip()
            if line.startswith("G3dErrFileVersion "):
                versions.add(line.split()[-1])
                title = ""
            if line.endswith(":Title"):
                title = line[:-6].strip()
            if line == "BEGIN_ERR":
                if pending is not None:
                    add("mesh_partial", rel, pending["line"], "Incomplete mesh flag")
                pending = {"line": i, "label": "", "stats": ""}
            elif line == "END_ERR":
                if pending is None or not pending["label"]:
                    add("mesh_partial", rel, i, "Empty mesh flag")
                else:
                    label = pending["label"]
                    category = "mesh_flag"
                    if "small mesh segment" in label.lower():
                        category = "small_mesh_segment"
                    elif _category(label) == "mesh_quality":
                        category = "mesh_quality"
                    counts[category] += 1
                    match = re.search(r"Pass\s*#(\d+)", title)
                    passes[match[1] if match else "unknown"] += 1
                    message = " | ".join(part for part in (title, label, pending["stats"]) if part)
                    add(category, rel, pending["line"], message)
                pending = None
            elif pending is not None and line:
                if not pending["label"]:
                    pending["label"] = line[:240]
                elif "statistics" in line.lower():
                    pending["stats"] = line[:240]
    if pending is not None:
        add("mesh_partial", rel, pending["line"], "Incomplete mesh flag")
    if not versions:
        add("mesh_format", rel, None, "No recognized G3dErrFileVersion header")
    return {"file": rel, "versions": sorted(versions), "records": dict(counts),
            "records_by_pass": dict(passes)}


def diagnose(directory):
    """Summarize log signals and adaptive evidence without opening a project."""
    root = Path(directory)
    single = root.is_file() and root.suffix.lower() in {".log", ".txt", ".g3derr"}
    if single:
        state = {"status": "log_only"}
    else:
        require((root / "result.json").is_file(), "Expected a bridge run or .log/.txt/.g3derr file", "input_error")
        state = json.loads((root / "result.json").read_text(encoding="utf-8"))
    signals = {}
    traces = {}
    scanned = 0
    progress = None
    active = None
    version = None
    products = set()

    def add(kind, source, line_number, msg):
        group = signals.setdefault(kind, {"count": 0, "examples": []})
        group["count"] += 1
        if len(group["examples"]) < 3:
            group["examples"].append({"file": source, "line": line_number, "message": msg[:500]})

    patterns = ("processes/*/process.log", "processes/*/journal.log",
                "processes/*/validation*.log", "processes/*/exception.txt",
                "model/*.batchinfo/*.log", "model/batch.log", "evidence/*/validation.log")
    latest = active_time = -1
    mesh = []
    seen_flags = {}
    mesh_files = ([root] if root.suffix.lower() == ".g3derr" else []) if single else sorted(
        root.glob("model/*.aedtresults/**/*.g3derr"))
    for path in mesh_files:
        rel = path.name if single else path.relative_to(root).as_posix()
        try:
            # AEDT also uses this extension on a directory containing current.g3derr.
            if path.is_dir():
                continue
            # HFSS can mirror identical flags under both .g3derr and .cmesh.
            match = re.fullmatch(r"(DV\d+_S\d+)_V\d+\.(?:cmesh|g3derr)", path.parent.name)
            if match:
                digest = hashlib.sha256()
                with path.open("rb") as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(block)
                key = (path.parent.parent, match[1], path.name, digest.digest())
                if key in seen_flags:
                    seen_flags[key].setdefault("identical_copies", []).append(rel)
                    continue
            mesh.append(_mesh_records(path, rel, add))
            if match:
                seen_flags[key] = mesh[-1]
        except OSError as exc:
            add("mesh_unavailable", rel, None, str(exc))
    for pattern in (() if single and mesh_files else ("",) if single else patterns):
        for path in ([root] if single else sorted(root.glob(pattern))):
            rel = path.name if single else path.relative_to(root).as_posix()
            try:
                modified = path.stat().st_mtime_ns
                with path.open("rb") as raw:
                    encoding = "utf-16" if raw.read(2) in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
                with path.open(encoding=encoding, errors="replace") as stream:
                    scanned += 1
                    for i, line in enumerate(stream, 1):
                        kind = _category(line)
                        if kind:
                            add(kind, rel, i, line.strip())
                        if "[CONVERGE]" in line and modified >= latest:
                            latest = modified
                            progress = {"file": rel, "line": i, "message": line.strip()[:500]}
                        if "[progress:" in line.lower() and modified >= active_time:
                            active_time = modified
                            active = {"file": rel, "line": i, "message": line.strip()[:500]}
                        if line.startswith("Ansys Electronics Desktop Version "):
                            version = line.strip()
                        if "Product:" in line:
                            match = re.search(r"Product:\s*([A-Za-z0-9_ +.-]{1,60} Version \d+(?:\.\d+)+)", line)
                            if match:
                                products.add(match[1].strip())
            except OSError as exc:
                add("log_unavailable", rel, None, str(exc))
    for path in ([] if single else sorted(root.glob("evidence/*/convergence.EMConvData"))):
        rel = path.relative_to(root).as_posix()
        trace = traces[path.parent.name] = _trace(path)
        if trace["converged"] is not True:
            add("convergence", rel, None, "Solver convergence is false or unavailable")
        tail = [row.get("delta_pct") for row in trace["last_passes"]]
        if len(tail) == 3 and all(x is not None for x in tail) and tail[0] < tail[1] < tail[2]:
            add("rising_delta", rel, None, f"Last three changes increased (%) {tail}")
    error = state.get("error", {})
    if error.get("code") in ("reference_mismatch", "not_converged", "invalid_evidence", "mesh_mismatch"):
        add(error["code"], "result.json", None, error.get("message", ""))
    for check in state.get("checks", []):
        if check.get("status") == "failed":
            failure = check.get("error") or {}
            add(failure.get("code", "failed_check"), "result.json", None,
                f"{check.get('step', 'unknown')}: {failure.get('message', '')}")
    settings = [] if single or state.get("status") == "running" else [
        read_settings(path) for path in sorted(root.glob("model/*.aedt"))]
    return {"status": state.get("status"), "stage": state.get("stage"), "version": version,
            "saved_settings": settings, "solver_products": sorted(products),
            "scope": "log_only" if single else "run",
            "logs_scanned": scanned, "mesh_files": mesh, "signals": signals, "convergence": traces,
            "latest_solver_message": progress, "last_progress_message": active,
            "review_required": bool(
                signals or not (scanned or mesh) or state.get("status") in ("failed", "unchecked", "interrupted"))}
