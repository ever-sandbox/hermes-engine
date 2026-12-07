"""Relatório do ``hermes-report.json`` em Markdown: resumo do job e comentário do PR.

O dev lê de cima para baixo: veredito, o que bloqueia (com como corrigir), avisos, os gates e,
recolhidos, o plano, as versões e as informações.
"""

from hermes.contracts.report import FindingModel, GateResult, HermesReport, TargetPlan
from hermes.domain.branding import DEFAULT_BRAND, Alert, Brand, alert, cell, details, document
from hermes.domain.branding import table as md_table
from hermes.domain.findings import AWAITING_RULES, FindingClass, Severity
from hermes.domain.gate_jobs import GATE_LABEL
from hermes.domain.status import CacheStatus, is_success

__all__ = ["COMMENT_MARKER", "gate_markdown", "report_markdown"]

COMMENT_MARKER = "<!-- hermes:relatorio -->"
"""Identifica o comentário do Hermes no PR (atualizado a cada execução, nunca duplicado)."""

_GATE = {g.value: label for g, label in GATE_LABEL.items()}
_STATUS = {
    "passed": "✅ aprovado",
    "failed": "❌ reprovado",
    "error": "💥 erro",
    "blocked": "⛔ bloqueado",
    "waived": "🟡 dispensado",
}
_ENFORCEMENT = {"block": "bloqueia", "warn": "avisa", "observe": "observa", "off": "desligado"}
_CACHE = {CacheStatus.REUSED: "♻️ reaproveitada", CacheStatus.EXECUTED: "🔨 construída"}


def _seconds(value: float | None) -> str:
    if value is None:
        return "—"
    minutes, rest = divmod(round(value), 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"


def _gate_row(gate: GateResult) -> list[str]:
    name = _GATE.get(gate.gate, gate.gate)
    if gate.target:
        name += f" · `{gate.target}`"
    status = _STATUS.get(gate.status, f"⏭️ {gate.status}")
    enforcement = _ENFORCEMENT.get(gate.enforcement, gate.enforcement)
    return [name, enforcement, status, _seconds(gate.seconds)]


def _kind(f: FindingModel) -> str:
    """Separa o que é do dev do que não é: infraestrutura e espera por alguém."""
    if f.finding_class == FindingClass.INFRASTRUCTURE:
        return "🔧 **infraestrutura, não é o seu código:** "
    if f.rule_id in AWAITING_RULES:
        return "⏸️ **aguardando alguém:** "
    return ""


def _finding_row(f: FindingModel) -> list[str]:
    where = f"<br><sub>{cell(f.location)}</sub>" if f.location else ""
    return [f"`{f.rule_id}`", _kind(f) + cell(f.message) + where, cell(f.fix)]


def _findings(report: HermesReport, severity: Severity) -> list[FindingModel]:
    return [f for f in report.findings if f.severity == severity]


def _verdict(report: HermesReport, blocks: int, warns: int) -> str:
    waiting = [f for f in report.findings if f.severity == Severity.BLOCK]
    if waiting and all(f.rule_id in AWAITING_RULES for f in waiting):
        return alert(
            Alert.NOTE,
            "**Nada a corrigir: o PR aguarda aprovação.** Quem pode aprovar está abaixo; "
            "o check reavalia sozinho quando a pessoa aprovar.",
        )
    if is_success(report.verdict):
        extra = f" Há {warns} aviso(s) para olhar com calma." if warns else ""
        return alert(Alert.TIP, f"**Tudo certo.** O PR pode seguir para revisão e merge.{extra}")
    if blocks:
        return alert(
            Alert.CAUTION,
            f"**{blocks} bloqueio(s) impedem o merge.** Cada um diz abaixo como corrigir; "
            "o check roda de novo a cada push.",
        )
    return alert(Alert.CAUTION, "**O check reprovou.** Veja os gates abaixo e o log da execução.")


def _target_row(target: TargetPlan) -> list[str]:
    image = _CACHE.get(target.cache, "—")
    return [f"`{target.id}`", target.stack, image, cell("; ".join(target.reasons))]


def _plan(report: HermesReport) -> str:
    selected = [t for t in report.plan.targets if t.selected]
    waves = "\n".join(
        f"{i}. {', '.join(f'`{t}`' for t in wave)}"
        for i, wave in enumerate(report.plan.waves, start=1)
    )
    rows = [_target_row(t) for t in selected]
    body = md_table(["Target", "Stack", "Imagem", "Por que entrou"], rows) if rows else ""
    order = f"**Ordem de execução (ondas):**\n\n{waves}" if waves else ""
    summary = f"🧭 Plano: {len(selected)} de {len(report.plan.targets)} target(s)"
    return details(summary, "\n\n".join(p for p in (body, order) if p) or "Nada selecionado.")


def _versions(report: HermesReport) -> str:
    if not report.versions:
        return ""
    rows = [
        [
            f"`{v.target}`",
            v.previous or "—",
            f"**{v.version}**",
            v.level or "sem mudança versionável",
        ]
        for v in report.versions
    ]
    table = md_table(["Target", "Atual", "Próxima", "Nível"], rows)
    return details("🏷️ Versões que este código vai gerar", table)


def _info(report: HermesReport) -> str:
    infos = _findings(report, Severity.INFO)
    if not infos:
        return ""
    rows = [_finding_row(f) for f in infos]
    table = md_table(["Regra", "Informação", "Observação"], rows)
    return details(f"🔎 Informações ({len(infos)})", table)


def _gates(report: HermesReport) -> str:
    head = ["Gate", "Exigência", "Resultado", "Tempo"]
    rows = md_table(head, [_gate_row(g) for g in report.gates])
    tip = "Cada gate tem o seu job, com o log inteiro: veja a lista de checks do PR."
    return f"#### Gates\n\n{rows}\n\n<sub>{tip}</sub>"


def gate_markdown(report: HermesReport, job: str, brand: Brand = DEFAULT_BRAND) -> str:
    """Resumo do job de um gate (ADR 0032): só o resultado dele, sem plano nem versões."""
    blocks = _findings(report, Severity.BLOCK)
    warns = _findings(report, Severity.WARN)
    head = ["Regra", "O que aconteceu", "Como corrigir"]
    ok = is_success(report.verdict)
    label = _GATE.get(job, "Política")
    sections = [
        _verdict(report, len(blocks), len(warns)),
        f"#### ⛔ Bloqueios\n\n{md_table(head, [_finding_row(f) for f in blocks])}"
        if blocks
        else "",
        f"#### ⚠️ Avisos\n\n{md_table(head, [_finding_row(f) for f in warns])}" if warns else "",
        _gates(report) if report.gates else "",
        "O log completo deste gate está nos passos acima, um grupo por alvo ou scanner. "
        "O relatório de todos os gates fica no job **Relatório**.",
        _info(report),
    ]
    title = f"{'✅' if ok else '❌'} {label}"
    return document(brand, title, sections, kicker=f"commit <code>{report.run.sha[:7]}</code>")


def report_markdown(report: HermesReport, brand: Brand = DEFAULT_BRAND) -> str:
    """Relatório completo, com a identidade do Hermes e da organização."""
    blocks = _findings(report, Severity.BLOCK)
    warns = _findings(report, Severity.WARN)
    head = ["Regra", "O que aconteceu", "Como corrigir"]
    sections = [
        COMMENT_MARKER,
        _verdict(report, len(blocks), len(warns)),
        f"#### ⛔ Bloqueios\n\n{md_table(head, [_finding_row(f) for f in blocks])}"
        if blocks
        else "",
        f"#### ⚠️ Avisos\n\n{md_table(head, [_finding_row(f) for f in warns])}" if warns else "",
        _gates(report),
        _plan(report),
        _versions(report),
        _info(report),
    ]
    ok = is_success(report.verdict)
    title = "✅ CI aprovado" if ok else "❌ CI reprovado"
    kicker = f"commit <code>{report.run.sha[:7]}</code>"
    if report.security is not None:
        kicker += f" · nível <b>{report.security.level}</b> · modo <b>{report.security.mode}</b>"
    return document(brand, title, sections, kicker=kicker)
