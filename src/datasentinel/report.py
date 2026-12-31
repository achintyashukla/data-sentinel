"""Incident report model + markdown rendering."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Report:
    title: str
    severity: str
    root_cause: str
    evidence: list[str] = field(default_factory=list)
    impact: str = ""
    recommended_actions: list[str] = field(default_factory=list)
    mode: str = "heuristic"  # heuristic | claude
    usage: dict = field(default_factory=dict)

    def to_markdown(self) -> str:
        lines = [f"# Incident: {self.title}", "",
                 f"**Severity:** {self.severity}  \n**Investigated by:** {self.mode}", "",
                 "## Root cause", self.root_cause, ""]
        if self.evidence:
            lines += ["## Evidence", *[f"- {e}" for e in self.evidence], ""]
        if self.impact:
            lines += ["## Impact", self.impact, ""]
        if self.recommended_actions:
            lines += ["## Recommended actions", *[f"{i}. {a}" for i, a in
                                                  enumerate(self.recommended_actions, 1)], ""]
        if self.usage:
            lines.append(f"_Tokens: {self.usage}_")
        return "\n".join(lines)

    def text(self) -> str:
        return " ".join([self.title, self.root_cause, self.impact, *self.evidence,
                         *self.recommended_actions]).lower()
