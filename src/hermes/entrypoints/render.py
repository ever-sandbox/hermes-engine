"""Saída legível para humanos (terminal) e JSON canônico para máquinas."""

import json
from collections.abc import Iterable
from typing import TextIO

from hermes.domain.findings import Finding
from hermes.domain.rule_titles import rule_label
from hermes.services.doctor import Check
from hermes.services.planning import PlanOutcome
from hermes.services.scaffold import InitResult

__all__ = ["render_checks", "render_findings", "render_init", "render_plan", "render_plan_json"]

_ICON = {"block": "✗", "warn": "!", "info": "·"}


def render_findings(findings: Iterable[Finding], out: TextIO) -> None:
    """Um achado por bloco: o que, onde e como corrigir."""
    for f in findings:
        out.write(f"{_ICON[f.severity]} {rule_label(f.rule_id)} [{f.severity}] {f.message}\n")
        if f.location:
            out.write(f"    onde: {f.location}\n")
        out.write(f"    como corrigir: {f.fix}\n")


def render_plan(outcome: PlanOutcome, why: bool, out: TextIO) -> None:
    """Resumo do plano; com ``why``, o motivo de cada alvo."""
    plan, sec = outcome.plan, outcome.security
    selected = [t for t in plan.targets if t.selected]
    out.write(f"plano {plan.hash[:19]}  nível {sec.level}  modo {sec.mode}\n")
    out.write(f"targets: {len(selected)} de {len(plan.targets)} selecionados\n")
    for index, wave in enumerate(plan.waves, start=1):
        out.write(f"  onda {index}: {', '.join(wave)}\n")
    if why:
        for target in plan.targets:
            mark = "✓" if target.selected else "-"
            out.write(f"{mark} {target.id} ({target.stack}, {target.path})\n")
            for reason in target.reasons:
                out.write(f"    {reason}\n")
    render_findings(outcome.findings, out)


def render_plan_json(outcome: PlanOutcome, out: TextIO) -> None:
    """Plano no formato do contrato ``hermes-report`` (seção ``plan``) + achados."""
    payload = {
        "plan": outcome.plan.model_dump(mode="json"),
        "security": {"level": outcome.security.level, "mode": outcome.security.mode},
        "findings": [
            {
                "rule_id": f.rule_id,
                "severity": f.severity,
                "class": f.finding_class,
                "message": f.message,
                "fix": f.fix,
                "location": f.location,
            }
            for f in outcome.findings
        ],
    }
    out.write(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def render_init(result: InitResult, dry_run: bool, out: TextIO) -> None:
    """Arquivos criados e mantidos."""
    verb = "criaria" if dry_run else "criado"
    for path in result.created:
        out.write(f"+ {verb}: {path}\n")
    for path in result.kept:
        out.write(f"= já existe (mantido): {path}\n")
    for note in result.notes:
        out.write(f"! {note}\n")
    if not dry_run:
        out.write("Próximo passo: hermes doctor\n")


def render_checks(checks: Iterable[Check], out: TextIO) -> None:
    """Checklist do doctor."""
    for check in checks:
        icon = "·" if check.skipped else "✓" if check.ok else ("✗" if check.blocking else "!")
        out.write(f"{icon} {check.name}: {check.detail}\n")
