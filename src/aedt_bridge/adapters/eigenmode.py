"""Nominal HFSS eigenmode verification. Private file handling targets 2026 R1."""
import csv
import math
import re
import shutil

from ..errors import BridgeError, require
from ..jobs import positive


def validate(step, steps):
    opts = step.options
    require(set(opts) <= {"modes", "max_delta_pct", "consecutive", "min_passes", "mesh_from",
                          "reference_ghz", "max_error_pct"}
            and positive(opts.get("modes"), True) and positive(opts.get("max_delta_pct"))
            and positive(opts.get("consecutive"), True)
            and positive(opts.get("min_passes", 2), True),
            f"Check modes, max_delta_pct, consecutive and optional min_passes for {step.id}")
    if "reference_ghz" in opts or "max_error_pct" in opts:
        refs = opts.get("reference_ghz")
        require(isinstance(refs, list) and len(refs) == opts["modes"]
                and all(positive(f) for f in refs) and positive(opts.get("max_error_pct")),
                "Provide one positive reference_ghz per mode and a positive max_error_pct")
    if "mesh_from" in opts:
        src = opts["mesh_from"]
        require(src in step.after and steps[src].design == step.design,
                "mesh_from must be a direct predecessor in the same design")


def export(design, step, folder):
    """Self-contained function shipped into AEDT's embedded Python interpreter."""
    import os
    solution = step["setup"] + " : LastAdaptive"
    design.GetModule("Solutions").ExportEigenmodes(solution, "", os.path.join(folder, "native.eig"))
    report = design.GetModule("ReportSetup")
    kind = "Eigenmode Parameters"
    adaptive = step["setup"] + " : AdaptivePass"
    modes = list(report.GetAllQuantities(kind, "Data Table", adaptive, [], "Eigen Modes"))
    if len(modes) != step["options"]["modes"]:
        raise ValueError("Unexpected number of eigenmode series")
    title = "Bridge_Frequencies"
    names = list(report.GetAllReportNames())
    while title in names:
        title += "_"
    series = ["re(" + name + ")/1e9" for name in modes]
    report.CreateReport(title, kind, "Data Table", adaptive, [], ["Pass:=", ["All"]],
                        ["X Component:=", "Pass", "Y Component:=", series], [])
    report.ExportToFile(title, os.path.join(folder, "native.csv"), False)


def collect(step, project, folder):
    results = project.with_suffix(".aedtresults")
    index = (results / (step.design + ".asol")).read_text(errors="replace")
    ids = re.findall(r"SimSetupID=(\d+)\s+SimSetupName='" + re.escape(step.setup) + "'", index)
    require(len(ids) == 1, "Cannot uniquely identify nominal setup", "ambiguous_solution")
    matches = list((results / (step.design + ".results")).glob("*_S" + ids[0] + "_*.EMConvData"))
    require(len(matches) == 1, "Expected exactly one convergence file", "ambiguous_solution")
    shutil.copyfile(matches[0], folder / "convergence.EMConvData")
    if "mesh_from" in step.options:
        shutil.copyfile(matches[0].with_suffix(".profile"), folder / "mesh.profile")


def _check(test, message):
    require(test, message, "invalid_evidence")


def variation_label(folder):
    """Report the literal native header. An empty label is not a nominality claim."""
    try:
        with (folder / "native.eig").open(encoding="utf-8-sig") as stream:
            values = []
            for line in stream:
                if line.strip() and not line.lstrip().startswith("#"):
                    break
                match = re.fullmatch(r"\s*#\s*Variation:\s*(.*?)\s*", line)
                if match:
                    values.append(match[1])
    except (OSError, UnicodeError):
        return {"state": "unavailable"}
    if len(values) != 1:
        return {"state": "ambiguous" if values else "missing"}
    label = values[0]
    if len(label) >= 2 and label[0] == label[-1] == '"':
        label = label[1:-1]
    return {"state": "reported" if label else "blank", "label": label}


def _frequencies(folder, step):
    text = (folder / "native.eig").read_text(encoding="utf-8-sig")
    _check(re.search(r"(?m)^#\s*Design:\s*" + re.escape(step.design) + r"\s*$", text)
           and re.search(r"(?m)^#\s*Solution:\s*" + re.escape(step.setup)
                         + r"\s*:\s*LastAdaptive\s*$", text), "Wrong design or solution")
    _check(re.search(r"(?m)^#\s*Mode\s+Frequency \(GHz\)", text), "Expected GHz eigenvalues")
    values = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split()
        _check(len(parts) >= 2 and int(parts[0]) == len(values) + 1, "Missing mode")
        freq = float(parts[1])
        _check(positive(freq), "Invalid frequency")
        values.append(freq)
    _check(len(values) == step.options["modes"], "Unexpected number of modes")
    return values


def _history(folder, values):
    with (folder / "native.csv").open(encoding="utf-8-sig", newline="") as file:
        rows = csv.reader(file)
        header = next(rows, [])
        _check(header == ["Pass []"] + [f"re(Mode({i + 1}))/1e9 []" for i in range(len(values))],
               "Expected ordered frequency series in GHz")
        history = []
        padded = False
        for i, row in enumerate(rows, 1):
            _check(len(row) == len(header) and int(row[0]) == i, "Missing or short pass")
            current = list(map(float, row[1:]))
            if all(math.isnan(v) for v in current):
                padded = True
                continue
            _check(not padded and all(positive(v) for v in current), "Invalid adaptive series")
            history.append(current)
    _check(history and all(math.isclose(a, b, rel_tol=1e-8) for a, b in zip(history[-1], values)),
           "LastAdaptive disagrees with the final pass")
    return history


def read(step, folder, steps):
    values = _frequencies(folder, step)
    history = _history(folder, values)
    opts = step.options
    conv = (folder / "convergence.EMConvData").read_text(errors="replace")
    flags = re.findall(r"(?m)^\s*IsConverged=(\w+)\s*$", conv)
    _check(len(flags) == 1 and flags[0] in ("true", "false"), "Missing solver status")
    require(flags[0] == "true", "AEDT reported nonconvergence", "not_converged")
    blocks = re.findall(r"\$begin 'QuantityValues'(.*?)\$end 'QuantityValues'", conv, re.S)
    _check(len(blocks) == len(history), "Convergence and report pass counts differ")
    deltas = []
    for i, block in enumerate(blocks, 1):
        _check(re.findall(r"PassNo=(\d+)", block) == [str(i)], "Invalid pass order")
        if i > 1:
            fields = re.findall(r"MaxDeltaFreq\(([^,]+),", block)
            _check(len(fields) == 1, "Missing pass delta")
            delta = float(fields[0])
            _check(math.isfinite(delta) and delta >= 0, "Invalid pass delta")
            expected = max(abs(b / a - 1) for a, b in zip(history[i - 2], history[i - 1])) * 100
            _check(math.isclose(delta, expected, abs_tol=1e-7, rel_tol=1e-7),
                   f"Reported change disagrees with frequencies on pass {i}")
            deltas.append(delta)
    tail = deltas[-opts["consecutive"]:]
    require(len(history) >= opts.get("min_passes", 2) and len(tail) == opts["consecutive"]
            and max(tail) <= opts["max_delta_pct"],
            f"Pass policy failed, final deltas (%) {tail}", "not_converged")
    source = None
    if "mesh_from" in opts:
        source = steps[opts["mesh_from"]].setup
        profile = (folder / "mesh.profile").read_text(errors="replace")
        require(any("ProfileItem('Mesh'" in line and "Link" in line
                    and "This Project*, This Design* - " + source + " : LastAdaptive" in line
                    for line in profile.splitlines()), "Mesh source missing or incorrect", "mesh_mismatch")
    result = {"frequencies_ghz": values, "passes": len(history), "final_deltas_pct": tail,
              "solver_converged": True, "mesh_source": source}
    if "reference_ghz" in opts:
        errors = [100 * abs(f / ref - 1) for f, ref in zip(values, opts["reference_ghz"])]
        result.update(reference_ghz=opts["reference_ghz"], absolute_error_pct=errors)
        if max(errors) > opts["max_error_pct"]:
            raise BridgeError("reference_mismatch",
                              f"Converged frequencies {values} GHz exceed reference tolerance "
                              f"{opts['max_error_pct']}%, absolute relative errors (%) {errors}",
                              readout=result)
    return result
