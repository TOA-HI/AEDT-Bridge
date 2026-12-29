"""Advisory read-back of selected fields from text HFSS projects (AEDT 2026 R1)."""
import re


_SETUP = frozenset("""
    SetupType MinimumFrequency NumModes MaxDeltaFreq ConvergeOnRealFreq MaximumPasses
    MinimumPasses MinimumConvergedPasses PercentRefinement IsEnabled BasisOrder
    DoLambdaRefine DoMaterialLambda
""".split())
_MESH = frozenset("""
    Type Enabled RefineInside RestrictElem NumMaxElem RestrictLength MaxLength
""".split())
_SECTION = re.compile(r"\$(begin|end) '([^']+)'")
_LIMIT = 32 * 1024 * 1024


def _designs(lines):
    stack = []
    design = entry = None
    for raw in lines:
        line = raw.strip()
        marker = _SECTION.fullmatch(line)
        if not stack and line != "$begin 'HFSSModel'":
            continue
        if marker:
            name = marker[2]
            if marker[1] == "begin":
                stack.append(name)
                if len(stack) == 1:
                    design = {"eigenmode_setups": [], "mesh_operations": []}
                if len(stack) == 4:
                    entry = {"name": name}
            else:
                if name != stack[-1]:
                    raise ValueError("Unbalanced HFSS sections")
                if len(stack) == 4:
                    if stack[1:3] == ["AnalysisSetup", "SolveSetups"] and entry.get("SetupType") == "HfssEigen":
                        design["eigenmode_setups"].append(entry)
                    elif stack[1:3] == ["MeshSetup", "MeshOperations"] and "Type" in entry:
                        design["mesh_operations"].append(entry)
                stack.pop()
                if not stack and design.get("Name"):
                    yield design
            continue
        key, sep, value = line.partition("=")
        if not sep:
            continue
        value = value.strip().strip("'")
        if len(stack) == 1 and key in ("Name", "SolutionType"):
            design[key] = value
        if len(stack) == 4 and (key in _SETUP or key in _MESH):
            entry[key] = value
    if stack:
        raise ValueError("Incomplete HFSS section")


def read_settings(path):
    """Keep strings and units as recorded. No evaluation or project modification."""
    result = {"file": path.name, "status": "unavailable", "designs": []}
    try:
        if path.stat().st_size > _LIMIT:
            return dict(result, reason="Project exceeds 32 MiB read-back limit")
        with path.open(encoding="utf-8-sig", errors="replace") as stream:
            designs = list(_designs(stream))
        if designs:
            return dict(result, status="partial", designs=designs)
        return dict(result, reason="No supported text HFSS design found")
    except (OSError, ValueError) as exc:
        return dict(result, reason=str(exc))
