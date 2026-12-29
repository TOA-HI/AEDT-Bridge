"""Original Maxwell capacitance matrix readout, in fF."""
import csv
import math
import re

from ..errors import require
from ..jobs import positive


def validate(step, steps):
    opts = step.options
    require(set(opts) <= {"frequency_hz", "net_count", "nets", "symmetry_atol_ff"}
            and positive(opts.get("frequency_hz")) and positive(opts.get("net_count"), True)
            and positive(opts.get("symmetry_atol_ff", 1e-6)),
            "Specify frequency_hz and net_count for Q3D")
    if "nets" in opts:
        names = opts["nets"]
        require(isinstance(names, list) and all(isinstance(n, str) and n for n in names)
                and len(names) == len(set(names)) == opts["net_count"], "Invalid net list")


def export(design, step, folder):
    import os
    design.ExportMatrixData(os.path.join(folder, "matrix.csv"), "C", "",
                            step["setup"] + ":LastAdaptive", "Original", "ohm", "nH", "fF",
                            "mSie", float(step["options"]["frequency_hz"]), "Maxwell",
                            0, False, 14, 22, True)


def _check(test, message):
    require(test, message, "invalid_evidence")


def parse_matrix(path, step):
    """Return a net list and a row-aligned square capacitance array."""
    opts = step.options
    text = path.read_text(encoding="utf-8-sig")
    meta, marker, data = text.partition("Capacitance Matrix")
    _check(marker and "Capacitance Matrix" not in data, "Expected one capacitance matrix")
    _check(re.search(r"(?m)^C Units:\s*fF\s*,", meta)
           and re.search(r"(?m)^Reduce Matrix:\s*Original\s*$", meta)
           and re.search(r"(?m)^Problem Type:\s*C\s*$", meta)
           and re.search(r"(?m)^" + re.escape(step.setup) + r"\s*:\s*LastAdaptive\s*$", meta),
           "Wrong units, reduction, problem type or setup")
    frequency = re.findall(r"(?m)^Frequency:\s*([0-9.eE+-]+)\s*([kMGT]?Hz)\s*$", meta)
    _check(len(frequency) == 1, "Missing or ambiguous frequency")
    number, unit = frequency[0]
    hz = float(number) * {"Hz": 1, "kHz": 1e3, "MHz": 1e6, "GHz": 1e9, "THz": 1e12}[unit]
    _check(math.isclose(hz, opts["frequency_hz"], rel_tol=1e-9), "Wrong matrix frequency")
    rows = csv.reader(data.strip().splitlines())
    header = next(rows, [])
    # AEDT 2026 R1 writes a trailing delimiter on the header only.
    if len(header) == opts["net_count"] + 2 and header[-1] == "":
        header.pop()
    names = header[1:]
    _check(header and not header[0] and len(names) == len(set(names)) == opts["net_count"]
           and all(n.strip() for n in names), "Invalid net headers or count")
    order = opts.get("nets", names)
    _check(set(names) == set(order), "Unexpected net labels")
    by_name = {}
    for row in rows:
        if not row or row == ["Conductance Matrix"]:
            break
        _check(len(row) == len(header) and row[0] in names and row[0] not in by_name,
               "Invalid row length or net")
        by_name[row[0]] = list(map(float, row[1:]))
    _check(set(by_name) == set(names), "Incomplete matrix")
    indexes = [names.index(n) for n in order]
    matrix = [[by_name[n][j] for j in indexes] for n in order]
    _check(all(math.isfinite(v) for row in matrix for v in row), "Nonfinite capacitance")
    _check(all(row[i] > 0 for i, row in enumerate(matrix)), "Nonpositive diagonal")
    return order, matrix


def read(step, folder, steps):
    nets, matrix = parse_matrix(folder / "matrix.csv", step)
    error = max(abs(v - matrix[j][i]) for i, row in enumerate(matrix) for j, v in enumerate(row))
    _check(error <= step.options.get("symmetry_atol_ff", 1e-6), "Asymmetric capacitance matrix")
    return {"net_count": len(nets), "max_asymmetry_ff": error,
            "frequency_hz": step.options["frequency_hz"], "units": "fF",
            "scope": "matrix_integrity_only", "file": "matrix.csv"}
