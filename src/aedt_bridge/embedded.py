"""Generate a journal using only bundled or explicitly registered source functions."""
import inspect
import json
import textwrap


def _walls(design):
    module = design.GetModule("BoundarySetup")
    entries = list(module.GetBoundaries() or [])
    if len(entries) % 2:
        raise ValueError("Unknown boundary inventory format")
    result = {}
    for name, kind in zip(entries[::2], entries[1::2]):
        result[name] = {"type": kind}
        if kind in ("Perfect E", "Perfect H"):
            result[name]["faces"] = sorted(int(v) for v in module.GetBoundaryAssignment(name))
    return result


def _edit(design, item):
    if design.GetDesignType() != "HFSS":
        raise ValueError("This edit requires HFSS")
    name = item["name"]
    if item["op"] == "replace_wall":
        b = design.GetModule("BoundarySetup")
        faces = sorted(item["faces"])
        if _walls(design).get(name) != {"type": item["from"], "faces": faces}:
            raise ValueError("Boundary type or face selection changed for " + name)
        editor = design.SetActiveEditor("3D Modeler")
        solid_faces = set(int(f) for obj in editor.GetObjectsInGroup("Solids")
                          for f in editor.GetFaceIDs(obj))
        if not set(faces).issubset(solid_faces):
            raise ValueError("Only explicit solid faces can be reassigned")
        b.DeleteBoundaries([name])
        args = ["NAME:" + name, "Faces:=", faces]
        if item["to"] == "Perfect E":
            b.AssignPerfectE(args + ["InfGroundPlane:=", False])
        else:
            b.AssignPerfectH(args)
        if _walls(design).get(name) != {"type": item["to"], "faces": faces}:
            raise ValueError("Boundary readback mismatch for " + name)
    elif item["op"] == "create_eigenmode":
        module = design.GetModule("AnalysisSetup")
        if design.GetSolutionType().lower() != "eigenmode" or name in list(module.GetSetups() or []):
            raise ValueError("Expected a new setup name on an eigenmode design")
        module.InsertSetup("HfssEigen", [
            "NAME:" + name, "MinimumFrequency:=", "%.12gGHz" % item["min_ghz"],
            "NumModes:=", int(item["modes"]), "MaxDeltaFreq:=", float(item["max_delta_pct"]),
            "ConvergeOnRealFreq:=", True, "MaximumPasses:=", int(item["max_passes"]),
            "MinimumPasses:=", int(item["min_passes"]),
            "MinimumConvergedPasses:=", int(item["consecutive"]),
            "PercentRefinement:=", int(item["refine_pct"]), "IsEnabled:=", True,
            "BasisOrder:=", int(item["basis_order"]), "DoLambdaRefine:=", True,
            "DoMaterialLambda:=", True, "SetLambdaTarget:=", False, "Target:=", 0.4])
        if name not in list(module.GetSetups() or []):
            raise ValueError("Setup creation failed")
    else:
        raise ValueError("Unsupported edit")


def _operate(desktop, cfg, folder):
    # This function runs inside AEDT. Stay compatible with its older Python syntax.
    import os
    project = desktop.OpenProject(cfg["project"])
    try:
        names = list(project.GetTopDesignList())
        if cfg["action"] == "export":
            step = cfg["step"]
            design = project.SetActiveDesign(step["design"])
            if design.GetName() != step["design"]:
                raise ValueError("Design selection failed")
            _export(design, step, folder)
            return {"exported": step["id"]}
        result = {"designs": names, "inventory": {}}
        targets = list(cfg["variables"])
        for step in cfg["steps"] + cfg.get("edits", []):
            if step["design"] not in targets:
                targets.append(step["design"])
        if not targets:
            targets = names
        for i, name in enumerate(targets):
            if name not in names:
                raise ValueError("Unknown design " + name)
            design = project.SetActiveDesign(name)
            if design.GetName() != name:
                raise ValueError("Design selection failed")
            details = {}
            result["inventory"][name] = details
            try:
                details["type"] = design.GetDesignType()
                details["variables"] = dict((k, design.GetVariableValue(k))
                                            for k in (design.GetVariables() or []))
                details["setups"] = list(design.GetModule("AnalysisSetup").GetSetups() or [])
            except Exception as exc:
                if cfg["action"] != "inspect":
                    raise
                details["unsupported"] = str(exc)
            try:
                details["reports"] = list(design.GetModule("ReportSetup").GetAllReportNames())
            except Exception:
                details["reports"] = None
            if details.get("type") == "HFSS":
                try:
                    details["solution_type"] = design.GetSolutionType()
                    details["boundaries"] = _walls(design)
                except Exception as exc:
                    details["boundary_error"] = str(exc)
            if cfg["action"] == "inspect":
                continue
            edits = [e for e in cfg.get("edits", []) if e["design"] == name]
            if edits:
                details["before"] = {"setups": details["setups"],
                                     "boundaries": details.get("boundaries")}
                for item in edits:
                    _edit(design, item)
                details["setups"] = list(design.GetModule("AnalysisSetup").GetSetups() or [])
                details["boundaries"] = _walls(design)
            for step in cfg["steps"]:
                if step["design"] != name:
                    continue
                if step["setup"] not in details["setups"]:
                    raise ValueError("Unknown setup " + step["setup"])
                if step["adapter"] == "hfss_eigenmode":
                    if details["type"] != "HFSS" or design.GetSolutionType().lower() != "eigenmode":
                        raise ValueError("Expected an HFSS eigenmode design")
                if step["adapter"] == "q3d_capacitance" and "q3d" not in details["type"].lower():
                    raise ValueError("Expected a Q3D design")
                if step["adapter"] == "report_csv":
                    if step["options"]["report"] not in (details["reports"] or []):
                        raise ValueError("Unknown saved report")
            changes = cfg["variables"].get(name, {})
            for key, value in changes.items():
                if key not in details["variables"]:
                    raise ValueError("Unknown variable " + key)
                design.SetVariableValue(key, value)
            for key, value in changes.items():
                actual = design.GetVariableValue(key)
                if actual.strip() != value.strip():
                    raise ValueError("Variable readback mismatch " + key)
                details["variables"][key] = actual
            log = os.path.join(folder, "validation_%d.log" % i)
            if not design.ValidateDesign(log):
                raise ValueError("Design validation failed for " + name)
            details["validated"] = True
        if cfg["variables"] or cfg.get("edits"):
            project.Save()
        return result
    finally:
        desktop.CloseProject(project.GetName())


def snapshot(exporter=None):
    """Read all source before starting AEDT so later edits cannot mix releases."""
    body = "import ScriptEnv, json, os, traceback\n"
    if exporter:
        source = textwrap.dedent(inspect.getsource(exporter))
        if not source.lstrip().startswith("def " + exporter.__name__ + "("):
            raise ValueError("Exporter source changed. Restart with a stable installation.")
        body += source
        body += "\n_export = " + exporter.__name__ + "\n"
    body += inspect.getsource(_walls) + "\n" + inspect.getsource(_edit) + "\n" + inspect.getsource(_operate)
    return body


def render(cfg, folder, source):
    body = source
    # Job data is quoted JSON, never interpolated as code or command arguments.
    body += "\ncfg = json.loads(" + ascii(json.dumps(cfg, allow_nan=False)) + ")\n"
    body += "folder = json.loads(" + ascii(json.dumps(str(folder))) + ")\n"
    body += """
try:
    ScriptEnv.Initialize("Ansoft.ElectronicsDesktop")
    payload = _operate(oDesktop, cfg, folder)
    with open(os.path.join(folder, "receipt.json"), "w") as stream:
        json.dump(payload, stream)
except:
    with open(os.path.join(folder, "exception.txt"), "w") as stream:
        stream.write(traceback.format_exc())
    raise
"""
    return body
