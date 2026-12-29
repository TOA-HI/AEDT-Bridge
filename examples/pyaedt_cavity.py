"""Build and solve the 40 x 15 x 30 mm PEC reference cavity once."""
from dataclasses import asdict
import os
from pathlib import Path
import sys

from ansys.aedt.core import Hfss
from aedt_bridge import load_job
from aedt_bridge.adapters import eigenmode


def check(value, action):
    if not value:
        raise RuntimeError("HFSS failed to " + action)
    return value


def main(project, job_file, evidence):
    step, = load_job(job_file).steps
    if project.exists() or step.adapter != "hfss_eigenmode":
        raise ValueError("Use --new-project with the cavity eigenmode job")
    folder = evidence / step.id
    folder.mkdir()
    version = os.environ.get("BRIDGE_AEDT_VERSION", "2026.1")
    app = Hfss(project=str(project), design=step.design, solution_type="Eigenmode",
               version=version, new_desktop=True, non_graphical=True, close_on_exit=True)
    try:
        print("Ansys Electronics Desktop Version " + str(app.desktop_class.aedt_version_id))
        app.modeler.model_units = "mm"
        box = check(app.modeler.create_box([0, 0, 0], [40, 15, 30], name="Interior",
                                           material="vacuum"), "create box")
        faces = [face.id for face in box.faces]
        if len(faces) != 6:
            raise ValueError("Expected six wall faces")
        check(app.assign_perfect_e(faces, name="PEC_Walls"), "assign electric walls")
        check(app.mesh.assign_length_mesh(box.name, maximum_length=5, maximum_elements=None,
                                          name="InteriorMesh"), "refine interior")
        setup = check(app.create_setup(name=step.setup), "create setup")
        setup.auto_update = False
        setup.props.update(dict(MinimumFrequency="5GHz", NumModes=2, MaxDeltaFreq=0.03,
                                ConvergeOnRealFreq=True, MaximumPasses=12, MinimumPasses=4,
                                MinimumConvergedPasses=2, PercentRefinement=25, BasisOrder=2,
                                DoLambdaRefine=True, DoMaterialLambda=True))
        check(setup.update(), "update setup")
        check(app.save_project(), "save model")
        check(app.odesign.ValidateDesign(str(folder / "validation.log")), "validate model")
        print("[progress: analyzing] " + step.setup)
        check(app.analyze_setup(step.setup, blocking=True), "solve setup")
        check(app.save_project(), "save solved project")
        print("[progress: exporting] " + step.setup)
        eigenmode.export(app.odesign, asdict(step), folder)
    finally:
        app.release_desktop(close_projects=True, close_desktop=True)
    eigenmode.collect(step, project, folder)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
