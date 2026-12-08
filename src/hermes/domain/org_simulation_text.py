"""Texto da simulação do ``hermes-org.yml``: comentário do PR do ``.github`` e JSON. Puro."""

from collections.abc import Sequence
from typing import Any

from hermes.domain.branding import Alert, Brand, alert, cell, details, document, table
from hermes.domain.org_simulation import RepoOutcome, Simulation, Verdict, sorted_outcomes

__all__ = ["MARKER", "simulation_doc", "simulation_markdown", "summary_line"]

MARKER = "<!-- hermes:org-simular -->"
_LABEL = {Verdict.RED: "**ficaria vermelho**", Verdict.CHANGES: "muda", Verdict.SAME: "igual"}


def summary_line(sim: Simulation) -> str:
    """``N repositórios: X ficariam vermelhos, Y mudam de comportamento, Z iguais``."""
    red, changes, same = (sim.count(v) for v in (Verdict.RED, Verdict.CHANGES, Verdict.SAME))
    line = (
        f"{len(sim.outcomes)} repositórios: {red} ficariam vermelhos, {changes} mudam de "
        f"comportamento, {same} iguais"
    )
    risky = sum(1 for o in sim.outcomes if o.verdict is Verdict.CHANGES and o.risks)
    already = sum(1 for o in sim.outcomes if o.already_red)
    extra = [f"{risky} podem ficar vermelhos (não estimado)"] if risky else []
    extra += [f"{already} já vermelhos hoje"] if already else []
    return line + (f" ({'; '.join(extra)})" if extra else "")


def _bullets(prefix: str, items: Sequence[str]) -> list[str]:
    return [f"{prefix}{item}" for item in items]


def _why(outcome: RepoOutcome) -> str:
    parts = [
        *_bullets("vermelho: ", outcome.red),
        *_bullets("pode ficar vermelho: ", outcome.risks),
        *outcome.changes,
        *_bullets("afrouxa (GOV010): ", outcome.loosens),
        *_bullets("aperta: ", outcome.tightens),
        *outcome.notes,
        *_bullets("já vermelho hoje: ", outcome.already_red),
    ]
    return "<br>".join(cell(p) for p in parts) or "—"


def _row(outcome: RepoOutcome) -> list[str]:
    return [f"`{cell(outcome.repo)}`", _LABEL[outcome.verdict], _why(outcome)]


def simulation_markdown(sim: Simulation, brand: Brand) -> str:
    """Comentário do PR: resumo, a tabela por repositório e o que muda na org."""
    sections = [MARKER, f"**{summary_line(sim)}**"]
    if sim.invalid:
        sections.append(alert(Alert.CAUTION, f"O hermes-org.yml novo é inválido:\n{sim.invalid}"))
    loosened = [o.repo for o in sim.outcomes if o.loosens]
    if loosened:
        note = (
            f"Afrouxa em {len(loosened)} repositório(s): o merge pede a aprovação de um "
            "aprovador da org (ADR 0030, GOV010) e do time de plataforma (ADR 0036)."
        )
        sections.append(alert(Alert.WARNING, note))
    rows = [_row(o) for o in sorted_outcomes(sim.outcomes)]
    if rows:
        sections.append(table(["Repositório", "Resultado", "Por quê / o que muda"], rows))
    if sim.org_changes:
        body = "\n".join(f"- `{cell(line)}`" for line in sim.org_changes)
        sections.append(
            details(f"Campos do hermes-org.yml que mudam ({len(sim.org_changes)})", body)
        )
    if sim.skipped:
        names = ", ".join(f"`{cell(n)}`" for n in sim.skipped)
        sections.append(f"Fora da conta (chamam o engine, sem hermes.yml): {names}.")
    sections.append(
        "<sub>Estimativa: erros de config e de política são certos; TBD001/TBD002 vêm dos PRs "
        "que entraram na main nos últimos 30 dias; gates, TBD003 e regras de banco que passam a "
        "bloquear não são estimados.</sub>"
    )
    return document(brand, "Simulação do hermes-org.yml", sections)


def simulation_doc(sim: Simulation) -> dict[str, Any]:
    """Mesmo resultado em JSON."""
    return {
        "org": sim.org,
        "resumo": {
            "repositorios": len(sim.outcomes),
            **{v.value: sim.count(v) for v in Verdict},
            "texto": summary_line(sim),
        },
        "invalido": sim.invalid,
        "fora": list(sim.skipped),
        "org_muda": list(sim.org_changes),
        "repositorios": [
            {
                "repositorio": o.repo,
                "resultado": o.verdict.value,
                "vermelho": list(o.red),
                "risco": list(o.risks),
                "muda": list(o.changes),
                "afrouxa": list(o.loosens),
                "aperta": list(o.tightens),
                "ja_vermelho": list(o.already_red),
                "notas": list(o.notes),
            }
            for o in sorted_outcomes(sim.outcomes)
        ],
    }
