"""Data contracts shared by skills, the runner and the report builder.

Skills may import ONLY from this module. Keep it dependency-light (pydantic only).
"""
import hashlib
from typing import Literal, Optional

from pydantic import BaseModel, Field

Axis = Literal["security", "green_it", "accessibility", "general_practices"]
Severity = Literal["critical", "major", "minor"]
Basis = Literal["measured", "estimated"]
Status = Literal["candidate", "confirmed", "dismissed"]
RemediationSource = Literal["template", "llm"]

SEVERITY_ORDER = {"critical": 3, "major": 2, "minor": 1}


def make_id(*parts) -> str:
    """Stable finding id: the same skill, rule, file and line always give the same id (needed for merging)."""
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:12]


class Finding(BaseModel):
    id: str
    axis: Axis
    rule_id: str
    title: str
    severity: Severity
    confidence: float = Field(0.5, ge=0, le=1)  # confidence the issue is REAL; separate from severity
    basis: Basis = "measured"
    file: Optional[str] = None
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    evidence: str = ""  # must never contain a raw secret
    explanation: str = ""
    remediation: str = ""
    remediation_source: RemediationSource = "template"
    status: Status = "candidate"
    produced_by: str = ""  # "skill:tool > skill:model" chain, so a degraded run is visible
    metrics: dict[str, float] = Field(default_factory=dict)  # measured values, e.g. {"size_bytes": 2400000}


class SkillResult(BaseModel):
    findings: list[Finding] = Field(default_factory=list)  # only the findings this skill created or touched
    status: Literal["ok", "skipped", "failed"] = "ok"
    notes: str = ""
    stats: dict = Field(default_factory=dict)
    data: dict = Field(default_factory=dict)  # non-finding output (the profiler's profile.json)


def merge_findings(base: list[Finding], updates: list[Finding]) -> list[Finding]:
    """Merge by id, later wins. Order of first appearance is kept."""
    merged = {f.id: f for f in base}
    for f in updates:
        merged[f.id] = f
    return list(merged.values())
