"""Read a saved AEDT report on any design supporting ReportSetup."""
import csv
import math

from ..errors import require
from ..jobs import positive


def validate(step, steps):
    opts = step.options
    cols = opts.get("numeric_columns")
    require(set(opts) <= {"report", "numeric_columns", "min_rows"}
            and isinstance(opts.get("report"), str) and opts["report"].strip()
            and isinstance(cols, list) and cols and all(isinstance(c, str) and c for c in cols)
            and len(set(cols)) == len(cols) and positive(opts.get("min_rows", 1), True),
            "Specify a report name and unique numeric_columns")


def export(design, step, folder):
    import os
    module = design.GetModule("ReportSetup")
    name = step["options"]["report"]
    if name not in list(module.GetAllReportNames()):
        raise ValueError("Unknown saved report " + name)
    module.ExportToFile(name, os.path.join(folder, "report.csv"), False)


def read(step, folder, steps):
    opts = step.options
    with (folder / "report.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream)
        header = next(rows, [])
        require(len(header) == len(set(header)) and set(opts["numeric_columns"]) <= set(header),
                "Missing or duplicate report columns", "invalid_evidence")
        indices = [header.index(c) for c in opts["numeric_columns"]]
        count = 0
        for row in rows:
            require(len(row) == len(header) and all(math.isfinite(float(row[i])) for i in indices),
                    "Invalid report row", "invalid_evidence")
            count += 1
    require(count >= opts.get("min_rows", 1), "Insufficient report rows", "invalid_evidence")
    return {"scope": "report_integrity_only", "file": "report.csv", "rows": count,
            "numeric_columns": opts["numeric_columns"]}
