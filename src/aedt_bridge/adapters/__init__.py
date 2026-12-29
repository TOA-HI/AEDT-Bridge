"""Adapters supply trusted Python functions, never code from a job file."""
from dataclasses import dataclass
from typing import Callable

from ..errors import require
from . import eigenmode, q3d, report


@dataclass(frozen=True)
class Adapter:
    validate: Callable
    export: Callable | None
    read: Callable | None
    collect: Callable | None = None


def _generic(step, steps):
    require(not step.options, "The generic adapter accepts no options")


_registry = {
    "generic": Adapter(_generic, None, None),
    "report_csv": Adapter(report.validate, report.export, report.read),
    "hfss_eigenmode": Adapter(eigenmode.validate, eigenmode.export, eigenmode.read,
                              eigenmode.collect),
    "q3d_capacitance": Adapter(q3d.validate, q3d.export, q3d.read),
}


def register(name: str, adapter: Adapter):
    require(isinstance(name, str) and name and name not in _registry, "Invalid or taken adapter name")
    require(isinstance(adapter, Adapter) and callable(adapter.validate)
            and callable(adapter.read), "Adapters require validation and reading")
    _registry[name] = adapter


def lookup(name: str) -> Adapter:
    require(name in _registry, f"Unknown adapter {name!r}")
    return _registry[name]
