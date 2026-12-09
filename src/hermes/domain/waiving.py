"""Aplicação dos waivers ativos aos achados dos gates executados.

O waiver (``.hermes/waivers.yml``, lido da branch base e já validado) dispensa um gate por nome
(``regra: sast``) num target (``alvo: <caminho do target>``) ou no repositório inteiro (sem
``alvo``). O achado dispensado continua no relatório como informação, com dono e validade, e o
resultado do gate fica ``waived``. Achado marcado como não dispensável nunca é dispensado. É o caso
do que traz uma vulnerabilidade CRITICAL: quem marca é o relatório estruturado do Trivy
(``domain/scan_reports``), não o texto do achado.
"""

from collections.abc import Iterable, Mapping
from dataclasses import replace

from hermes.domain.findings import Finding, Severity
from hermes.domain.governance import WaiverEntry
from hermes.domain.levels import Gate

__all__ = ["GATE_RULE", "gate_of", "waive", "waive_named", "waiver_hint"]

GATE_RULE: Mapping[Gate, tuple[str, ...]] = {
    Gate.TEST: ("TST001",),
    Gate.BUILD: ("BLD001",),
    Gate.SECRETS: ("SEC001",),
    Gate.SAST: ("SAS001",),
    Gate.VULNERABILITY: ("VUL001",),
    Gate.SCA: ("SCA001",),
    Gate.SBOM: ("SBM001",),
    Gate.SIGNATURE: ("SIG001", "SIG002"),
}
"""Regras dos achados de cada gate executado (a primeira é a do resultado do gate)."""


def waiver_hint(name: str, lead: str = "Planejado?") -> str:
    """Como pedir o waiver ``name``: a quem (PR próprio) e com o quê (dono, motivo, validade)."""
    return (
        f"{lead} Abra um PR só com o `.hermes/waivers.yml` (regra `{name}`, com dono, motivo "
        'e validade); o guia "Pedir um waiver" da documentação mostra o formato.'
    )


_GATE_BY_RULE = {rule: gate for gate, rules in GATE_RULE.items() for rule in rules}


def gate_of(rule_id: str) -> Gate | None:
    """Gate que produz o achado, se for de um gate executado."""
    return _GATE_BY_RULE.get(rule_id)


def _matching(
    finding: Finding, waivers: Iterable[WaiverEntry], paths: Mapping[str, str]
) -> tuple[WaiverEntry, Gate] | None:
    gate = gate_of(finding.rule_id)
    if gate is None or not finding.waivable:
        return None
    path = paths.get(finding.location or "")
    for waiver in waivers:
        if waiver.rule == gate.value and (waiver.target is None or waiver.target == path):
            return waiver, gate
    return None


def waive(
    findings: Iterable[Finding], waivers: Iterable[WaiverEntry], paths: Mapping[str, str]
) -> tuple[list[Finding], set[tuple[Gate, str | None]]]:
    """Achados com os dispensados rebaixados a informação, e os (gate, alvo) dispensados.

    ``paths``: ID do target -> caminho (o ``alvo`` do waiver é um caminho).
    """
    active = tuple(waivers)
    result: list[Finding] = []
    waived: set[tuple[Gate, str | None]] = set()
    for finding in findings:
        match = _matching(finding, active, paths)
        if match is None:
            result.append(finding)
            continue
        waiver, gate = match
        waived.add((gate, finding.location))
        note = f"dispensado por waiver de {waiver.owner} até {waiver.expires}: "
        result.append(replace(finding, severity=Severity.INFO, message=note + finding.message))
    return result, waived


def waive_named(
    findings: Iterable[Finding], waivers: Iterable[WaiverEntry], names: Mapping[str, str]
) -> list[Finding]:
    """Rebaixa a informação os achados de regras de PR com waiver por nome (TBD, DB).

    ``names``: nome do waiver -> regra que ele dispensa. Vale só o waiver sem ``alvo`` (o repo
    todo); achado não dispensável nunca é rebaixado.
    """
    by_rule = {names[w.rule]: w for w in waivers if w.rule in names and w.target is None}
    result: list[Finding] = []
    for finding in findings:
        waiver = by_rule.get(finding.rule_id)
        if waiver is None or not finding.waivable:
            result.append(finding)
            continue
        note = f"dispensado por waiver de {waiver.owner} até {waiver.expires}: "
        result.append(replace(finding, severity=Severity.INFO, message=note + finding.message))
    return result
