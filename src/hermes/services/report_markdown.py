"""Relatório do ``hermes-report.json`` em Markdown: resumo do job e comentário do PR.

O dev lê de cima para baixo: veredito, o que bloqueia (com como corrigir), avisos, os gates e,
recolhidos, o plano, as versões e as informações.
"""

import re

from hermes.contracts.report import FindingModel, GateResult, HermesReport, TargetPlan
from hermes.domain.branding import DEFAULT_BRAND, Alert, Brand, alert, cell, details, document
from hermes.domain.branding import table as md_table
from hermes.domain.findings import AWAITING_RULES, FindingClass, Severity
from hermes.domain.gate_jobs import GATE_LABEL
from hermes.domain.levels import Gate
from hermes.domain.overlay_images import MIGRATION_SUFFIX
from hermes.domain.rule_titles import RULE_TITLE, rule_url
from hermes.domain.status import CacheStatus, is_success

__all__ = ["COMMENT_MARKER", "gate_markdown", "report_markdown"]

COMMENT_MARKER = "<!-- hermes:relatorio -->"
"""Identifica o comentário do Hermes no PR (atualizado a cada execução, nunca duplicado)."""

_GATE = {g.value: label for g, label in GATE_LABEL.items()}
_STATUS = {
    "passed": "✅ passou",
    "failed": "❌ falhou",
    "error": "💥 erro",
    "blocked": "⛔ bloqueado",
    "waived": "🟡 dispensado por waiver",
}
_ENFORCEMENT = {"block": "bloqueia", "warn": "avisa", "observe": "observa", "off": "desligado"}
_CACHE = {CacheStatus.REUSED: "♻️ reaproveitada", CacheStatus.EXECUTED: "🔨 construída"}


def _seconds(value: float | None) -> str:
    if value is None:
        return "—"
    minutes, rest = divmod(round(value), 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"


def _migration_of(gate: GateResult, known: set[str]) -> str | None:
    """Target dono do build da imagem de migração (``<target>-banco``), se o gate for ele."""
    target = gate.target
    if gate.gate != Gate.BUILD or not target or target in known:
        return None
    owner = target.removesuffix(MIGRATION_SUFFIX)
    return owner if owner != target else None


def _gate_row(gate: GateResult, known: set[str]) -> list[str]:
    name = _GATE.get(gate.gate, gate.gate)
    owner = _migration_of(gate, known)
    if owner:
        name = f"Imagem de migração · `{owner}`"
    elif gate.target:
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


def _rule(rule_id: str, docs: str | None) -> str:
    """``[`TBD001` · branch longa](<docs>/referencia/regras/#tbd001)`` (sem docs, sem link)."""
    title = RULE_TITLE.get(rule_id)
    text = f"`{rule_id}` · {title}" if title else f"`{rule_id}`"
    url = rule_url(rule_id, docs)
    return f"[{text}]({url})" if url else text


def _code(text: str) -> str:
    """Bloco de código que aguenta crases no conteúdo."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}text\n{text.strip()}\n{fence}"


def _split(text: str) -> tuple[str, str]:
    """Primeira linha (o resumo) e o resto (log, achados do scanner, Dockerfile)."""
    head, _, rest = text.strip().partition("\n")
    return head.strip().removesuffix(":"), rest.strip()


def _multiline(f: FindingModel) -> bool:
    return "\n" in f.message.strip() or "\n" in f.fix.strip()


_SCANNED = frozenset({"SEC001", "SAS001", "VUL001", "SCA001"})


def _finding_row(f: FindingModel, docs: str | None) -> list[str]:
    where = f"<br><sub>{cell(f.location)}</sub>" if f.location else ""
    return [_rule(f.rule_id, docs), _kind(f) + cell(f.message) + where, cell(f.fix)]


def _finding_block(f: FindingModel, docs: str | None) -> str:
    """Um achado em parágrafos, legível no celular; o log fica recolhido abaixo."""
    what, log = _split(f.message)
    fix, recipe = _split(f.fix)
    where = f" · `{f.location}`" if f.location else ""
    end = "" if what.endswith((".", "!", "?")) else "."
    parts = [
        f"**{_rule(f.rule_id, docs)}**{where}",
        _kind(f).strip().removesuffix(":**") + ".**" if _kind(f) else "",
        f"**O que aconteceu:** {what}{end}",
        f"**Como corrigir:** {fix}",
        _code(recipe) if recipe else "",
        details("Achados" if f.rule_id in _SCANNED else "Trecho do log", _code(log)) if log else "",
    ]
    return "\n\n".join(p for p in parts if p)


def _finding_section(title: str, found: list[FindingModel], docs: str | None) -> str:
    """Bloqueios sempre em blocos; avisos de uma linha numa tabela, os longos em blocos."""
    if not found:
        return ""
    short = [] if title.startswith("⛔") else [f for f in found if not _multiline(f)]
    long = [f for f in found if f not in short]
    head = ["Regra", "O que aconteceu", "Como corrigir"]
    rows = md_table(head, [_finding_row(f, docs) for f in short]) if short else ""
    blocks = "\n\n".join(_finding_block(f, docs) for f in long)
    return "\n\n".join(p for p in (f"#### {title}", rows, blocks) if p)


def _findings(report: HermesReport, severity: Severity) -> list[FindingModel]:
    return [f for f in report.findings if f.severity == severity]


def _verdict(report: HermesReport, blocks: list[FindingModel], warns: int) -> str:
    if blocks and all(f.rule_id in AWAITING_RULES for f in blocks):
        return alert(
            Alert.NOTE,
            "**Nada a corrigir: o PR aguarda aprovação.** Quem pode aprovar está abaixo; "
            "o check reavalia sozinho quando a pessoa aprovar.",
        )
    if is_success(report.verdict):
        extra = f" Há {warns} aviso(s) para olhar com calma." if warns else ""
        return alert(Alert.TIP, f"**Tudo certo.** O PR pode seguir para revisão e merge.{extra}")
    infra = [f for f in blocks if f.finding_class == FindingClass.INFRASTRUCTURE]
    if (blocks and len(infra) == len(blocks)) or (not blocks and report.verdict == "error"):
        return alert(Alert.WARNING, _INFRA)
    if blocks:
        return alert(
            Alert.CAUTION,
            f"**{len(blocks)} bloqueio(s) impedem o merge.** Cada um diz abaixo como corrigir; "
            "o check roda de novo a cada push.",
        )
    return alert(
        Alert.CAUTION, "**O Hermes CI ficou vermelho.** Veja os gates abaixo e o log da execução."
    )


_INFRA = (
    "**Falha de infraestrutura, não é o seu código.** Use *Re-run failed jobs* na execução; "
    "se repetir, avise a plataforma."
)


def _target_row(target: TargetPlan, with_image: bool) -> list[str]:
    image = [_CACHE.get(target.cache, "—")] if with_image else []
    return [f"`{target.id}`", target.stack, *image, cell("; ".join(target.reasons))]


def _plan(report: HermesReport) -> str:
    """Plano recolhido; sem target selecionado (PR de promoção, só docs), nada."""
    selected = [t for t in report.plan.targets if t.selected]
    if not selected:
        return ""
    waves = "\n".join(
        f"{i}. {', '.join(f'`{t}`' for t in wave)}"
        for i, wave in enumerate(report.plan.waves, start=1)
    )
    with_image = any(t.cache in _CACHE for t in selected)
    head = ["Target", "Stack", *(["Imagem"] if with_image else []), "Por que entrou"]
    body = md_table(head, [_target_row(t, with_image) for t in selected])
    order = f"**Ordem de execução (ondas):**\n\n{waves}" if waves else ""
    summary = f"🧭 Plano: {len(selected)} de {len(report.plan.targets)} target(s)"
    return details(summary, "\n\n".join(p for p in (body, order) if p))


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


def _info(report: HermesReport, docs: str | None) -> str:
    infos = _findings(report, Severity.INFO)
    if not infos:
        return ""
    rows = [_finding_row(f, docs) for f in infos]
    table = md_table(["Regra", "Informação", "Observação"], rows)
    return details(f"🔎 Informações ({len(infos)})", table)


def _gates(report: HermesReport) -> str:
    head = ["Gate", "Exigência", "Resultado", "Tempo"]
    known = {t.id for t in report.plan.targets}
    rows = md_table(head, [_gate_row(g, known) for g in report.gates])
    tip = "Cada gate tem o seu job, com o log inteiro: veja a lista de checks do PR."
    return f"#### Gates\n\n{rows}\n\n<sub>{tip}</sub>"


def _problems(report: HermesReport, docs: str | None) -> list[str]:
    """Veredito, bloqueios e avisos: o começo de todo relatório."""
    blocks = _findings(report, Severity.BLOCK)
    warns = _findings(report, Severity.WARN)
    return [
        _verdict(report, blocks, len(warns)),
        _finding_section("⛔ Bloqueios", blocks, docs),
        _finding_section("⚠️ Avisos", warns, docs),
    ]


def _security(report: HermesReport) -> str:
    """`` · segurança wood (bloqueia)`` para o cabeçalho (vazio sem nível)."""
    if report.security is None:
        return ""
    mode = _ENFORCEMENT.get(report.security.mode, report.security.mode)
    return f" · segurança <b>{report.security.level}</b> ({mode})"


def gate_markdown(report: HermesReport, job: str, brand: Brand = DEFAULT_BRAND) -> str:
    """Resumo do job de um gate (ADR 0032): só o resultado dele, sem plano nem versões."""
    ok = is_success(report.verdict)
    label = _GATE.get(job, "Política")
    sections = [
        *_problems(report, brand.docs),
        _gates(report) if report.gates else "",
        "O log completo deste gate está nos passos acima, um grupo por target ou scanner. "
        "O relatório de todos os gates fica no job **Relatório**.",
        _info(report, brand.docs),
    ]
    title = f"{'✅' if ok else '❌'} {label}"
    return document(brand, title, sections, kicker=f"commit <code>{report.run.sha[:7]}</code>")


def report_markdown(report: HermesReport, brand: Brand = DEFAULT_BRAND) -> str:
    """Relatório completo, com a identidade do Hermes e da organização."""
    sections = [
        COMMENT_MARKER,
        *_problems(report, brand.docs),
        _gates(report),
        _plan(report),
        _versions(report),
        _info(report, brand.docs),
    ]
    ok = is_success(report.verdict)
    title = "✅ CI verde" if ok else "❌ CI vermelho"
    kicker = f"commit <code>{report.run.sha[:7]}</code>{_security(report)}"
    return document(brand, title, sections, kicker=kicker)
