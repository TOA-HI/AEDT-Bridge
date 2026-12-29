"""Versioned job input. Only explicit nominal setups are schedulable."""
from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path
import re

from .errors import BridgeError, require


def _unique(pairs):
    obj = {}
    for k, v in pairs:
        require(k not in obj, f"Duplicate JSON key {k!r}")
        obj[k] = v
    return obj


def _name(value):
    return (isinstance(value, str) and bool(value.strip()) and value == value.strip()
            and not re.search(r'[\x00-\x1f/\\:*?"<>|,]', value)
            and value not in {".", ".."})


def positive(value, integer=False):
    if integer:
        return type(value) is int and value > 0
    return type(value) in (int, float) and 0 < value < 1e100 and math.isfinite(value)


@dataclass(frozen=True)
class Step:
    id: str
    design: str
    setup: str
    after: list[str] = field(default_factory=list)
    adapter: str = "generic"
    options: dict = field(default_factory=dict)

    @property
    def selector(self):
        return f"{self.design}:Nominal:{self.setup}"


@dataclass(frozen=True)
class Job:
    project: str
    steps: list[Step]
    version: int = 1
    variables: dict[str, dict[str, str]] = field(default_factory=dict)
    timeout_s: int = 7200
    license_retries: int = 0
    edits: list[dict] = field(default_factory=list)

    @classmethod
    def parse(cls, obj):
        try:
            require(isinstance(obj, dict) and type(obj.get("version")) is int
                    and obj["version"] == 1, "Expected job version 1")
            require(isinstance(obj.get("steps"), list), "steps must be an array")
            job = cls(**{**obj, "steps": [Step(**v) for v in obj["steps"]]})
            job.ordered()
            return job
        except TypeError as exc:
            raise BridgeError("invalid_job", str(exc)) from exc

    def ordered(self) -> list[Step]:
        from .adapters import lookup

        require(type(self.version) is int and self.version == 1, "Expected version 1")
        require(isinstance(self.project, str) and "\0" not in self.project
                and Path(self.project).suffix.lower() == ".aedt", "Expected .aedt project")
        require(positive(self.timeout_s, True) and self.timeout_s <= 604800,
                "timeout_s must be 1 to 604800 per process")
        require(type(self.license_retries) is int and 0 <= self.license_retries <= 3,
                "license_retries must be 0 to 3")
        require(isinstance(self.variables, dict), "variables must be keyed by design")
        for design, values in self.variables.items():
            require(_name(design) and isinstance(values, dict) and values,
                    "Expected design variables")
            for name, expr in values.items():
                require(_name(name) and not name.startswith("$") and isinstance(expr, str)
                        and expr.strip() and not re.search(r"[\x00-\x1f]", expr),
                        "Use existing local variables with nonempty AEDT expressions")
        require(isinstance(self.steps, list) and len(self.steps) <= 500, "Up to 500 steps")
        pending = {}
        seen = set()
        for step in self.steps:
            require(isinstance(step, Step) and isinstance(step.id, str)
                    and re.fullmatch("[a-z][a-z0-9_-]{0,62}", step.id)
                    and not re.fullmatch("con|prn|aux|nul|com[0-9]|lpt[0-9]", step.id),
                    "Use a portable lowercase step ID")
            require(_name(step.design) and _name(step.setup), f"Invalid selector for {step.id}")
            require(step.id not in pending and step.selector.casefold() not in seen,
                    f"Duplicate ID or setup at {step.id}")
            require(isinstance(step.after, list) and all(isinstance(x, str) for x in step.after)
                    and len(set(step.after)) == len(step.after), "Expected unique predecessor IDs")
            require(isinstance(step.options, dict) and isinstance(step.adapter, str),
                    "Invalid adapter or options")
            pending[step.id] = step
            seen.add(step.selector.casefold())
        for step in self.steps:
            require(set(step.after) <= pending.keys(), f"Missing dependency for {step.id}")
            lookup(step.adapter).validate(step, pending)
        require(isinstance(self.edits, list), "edits must be an array")
        edited = set()
        for edit in self.edits:
            require(isinstance(edit, dict) and _name(edit.get("design"))
                    and _name(edit.get("name")), "Edits require a design and name")
            op = edit.get("op")
            require(op in ("replace_wall", "create_eigenmode"), "Unsupported edit")
            key = (edit["design"], op, edit["name"])
            require(key not in edited, "Duplicate edit")
            edited.add(key)
            if op == "replace_wall":
                faces = edit.get("faces")
                require(set(edit) == {"op", "design", "name", "from", "to", "faces"}
                        and (edit["from"], edit["to"]) in (("Perfect H", "Perfect E"), ("Perfect E", "Perfect H"))
                        and isinstance(faces, list) and faces and all(positive(i, True) for i in faces)
                        and len(faces) == len(set(faces)), "Specify opposite wall types and exact face IDs")
            else:
                args = {"modes", "min_passes", "max_passes", "consecutive", "refine_pct"}
                require(set(edit) == args | {"op", "design", "name", "min_ghz",
                                               "max_delta_pct", "basis_order"}
                        and all(positive(edit[k], True) for k in args)
                        and positive(edit["min_ghz"]) and positive(edit["max_delta_pct"])
                        and type(edit["basis_order"]) is int and edit["basis_order"] in (1, 2)
                        and edit["refine_pct"] <= 100
                        and max(edit["min_passes"], edit["consecutive"] + 1) <= edit["max_passes"],
                        "Invalid or incomplete HFSS eigenmode setup settings")
        order = []
        while pending:
            ready = [s for s in pending.values() if pending.keys().isdisjoint(s.after)]
            require(ready, f"Cyclic dependencies in {list(pending)}")
            for s in ready:
                order.append(pending.pop(s.id))
        return order


def load_job(path: str | Path) -> Job:
    """Resolve project paths relative to the job file, independent of caller cwd."""
    path = Path(path).resolve()
    try:
        # Let the JSON decoder recognize UTF-8 and PowerShell's UTF-16 files.
        obj = json.loads(path.read_bytes(), object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise BridgeError("invalid_job", str(exc)) from exc
    job = Job.parse(obj)
    return Job(**{**vars(job), "project": str((path.parent / job.project).resolve())})


def plan(job: Job):
    return {"version": 1, "project": job.project, "variables": job.variables,
            "edits": job.edits,
            "timeout_s": job.timeout_s, "license_retries": job.license_retries,
            "steps": [dict(asdict(s), selector=s.selector) for s in job.ordered()]}
