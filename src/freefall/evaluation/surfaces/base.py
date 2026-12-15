"""Evaluation surface protocol (architecture §5.1).

A surface knows how to execute one kind of scenario against one kind of
target. The harness only talks to these two methods; everything else
(prepare, execute, verify, cleanup) is the surface's private staging.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from ..models import EvalRun, Scenario


@runtime_checkable
class EvaluationSurface(Protocol):
    name: str

    def available(self) -> tuple[bool, str]:
        """(ok, instructions) — can this surface run here right now?"""
        ...

    def run(self, scenario: Scenario, cfg, out_dir: Path) -> EvalRun:
        """Execute one scenario and return its evaluated run."""
        ...
