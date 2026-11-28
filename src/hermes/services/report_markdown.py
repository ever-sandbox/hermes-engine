"""Resumo em Markdown do ``hermes-report.json`` (resumo do job e comentário de PR)."""

from hermes.contracts.report import GateResult, HermesReport
from hermes.domain.status import is_success

__all__ = ["report_markdown"]

_STATUS_ICON = {"passed": "✅", "failed": "❌", "error": "💥", "blocked": "⛔", "waived": "🟡"}


def _gate_line(gate: GateResult) -> str:
    icon = _STATUS_ICON.get(gate.status, "⏭️")
    return f"| {icon} `{gate.gate}` | {gate.enforcement} | {gate.status} |"


def report_markdown(report: HermesReport) -> str:
    """Tabela de gates, plano com motivos e achados com "como corrigir"."""
    ok = is_success(report.verdict)
    selected = [t for t in report.plan.targets if t.selected]
    lines = [
        f"## Hermes CI {'✅ aprovado' if ok else '❌ reprovado'}",
        "",
        f"Evento `{report.run.event}` · commit `{report.run.sha[:7]}` · "
        f"engine `{report.engine.ref}` · plano `{report.plan.hash[:19]}`",
        "",
        "| Gate | Exigência | Resultado |",
        "|---|---|---|",
        *(_gate_line(g) for g in report.gates),
        "",
        f"### Plano: {len(selected)} de {len(report.plan.targets)} alvos",
        "",
    ]
    for index, wave in enumerate(report.plan.waves, start=1):
        lines.append(f"- onda {index}: {', '.join(f'`{t}`' for t in wave)}")
    for target in selected:
        lines.append(f"- `{target.id}` ({target.stack}): {'; '.join(target.reasons)}")
    if report.versions:
        lines += ["", "### Versões", ""]
        lines += [
            f"- `{v.target}`: {v.previous or 'sem versão'} → **{v.version}**"
            + (f" ({v.level})" if v.level else " (sem mudança versionável)")
            for v in report.versions
        ]
    if report.findings:
        lines += ["", "### Achados", ""]
        lines += [
            f"- **{f.rule_id}** [{f.severity}] {f.message}<br>como corrigir: {f.fix}"
            for f in report.findings
        ]
    return "\n".join(lines) + "\n"
