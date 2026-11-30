"""Regras do hotfix (ADR 0020). Todas são da classe POLICY e nenhuma é dispensável.

- HOT001: branch ``hotfix/`` sem hotfix ligado na base (bloco ``ciclo.hotfix`` e canal
  ``hotfix_pr``).
- HOT002: autor do PR fora de ``hotfix.declarantes``.
- HOT003: título sem a chave do incidente (``[INC-123]``) quando ``exigir_incidente``.
- HOT004: hotfix só corrige: título ``fix`` sem ``!`` (versão PATCH).
- HOT005: pós-mortem vencido. Bloqueia hotfix novo; nos demais PRs é só aviso.
- HOT006: PR urgente sem aprovação de ``hotfix.aprovadores`` (nem autor, nem declarante).
- HOT007: PR comum que mexe em ``.hermes/hotfix/`` além de preencher ``posmortem_url``.
- HOT008: PR urgente que não bate com o registro (ou registro inválido).
- HOT009 (aviso, ``hermes validate``/``doctor``): bloco ``ciclo.hotfix`` que não liga nada.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.hotfix import HotfixRecord, incident_key

__all__ = [
    "approval_finding",
    "config_finding",
    "declaration_findings",
    "disabled_finding",
    "integrity_finding",
    "overdue_finding",
    "record_edit_finding",
]

_FIX_TITLE = re.compile(r"^fix(\([^)]*\))?: \S")
_HTTPS_URL = re.compile(r"^https://[^\s/]+\.[^\s/]+(/\S*)?$")
_POSMORTEM = "posmortem_url"


def _block(rule: str, message: str, fix: str, location: str) -> Finding:
    return Finding(rule, Severity.BLOCK, FindingClass.POLICY, message, fix, location, False)


def disabled_finding(location: str) -> Finding:
    """HOT001: o repositório não aceita hotfix (decidido pelo ``hermes.yml`` da base)."""
    return _block(
        "HOT001",
        "branch hotfix/ recusada: hotfix não está ligado neste repositório.",
        "Use uma branch comum (fix/...) ou ligue o hotfix num PR próprio: bloco ciclo.hotfix "
        "com declarantes e aprovadores e 'hotfix_pr' em ciclo.canais.",
        location,
    )


def _incident(title: str, required: bool) -> list[Finding]:
    if not required or incident_key(title):
        return []
    return [
        _block(
            "HOT003",
            "hotfix sem a chave do incidente no título.",
            "Coloque a chave entre colchetes no título, ex.: 'fix(api): corrige login [INC-123]'.",
            "título do PR",
        )
    ]


def _patch_only(title: str) -> list[Finding]:
    if _FIX_TITLE.match(title.strip()):
        return []
    return [
        _block(
            "HOT004",
            f"hotfix só corrige: o título precisa ser 'fix' sem '!' ({title.strip()!r}).",
            "Troque o título para 'fix(<target>): ...'. Funcionalidade nova ou quebra de "
            "compatibilidade vão pelo fluxo normal.",
            "título do PR",
        )
    ]


def declaration_findings(
    title: str | None, author: str, declarants: Sequence[str], is_declarant: bool, required: bool
) -> list[Finding]:
    """HOT002, HOT003 e HOT004 do PR que declara o hotfix (o hotfix já está ligado)."""
    findings: list[Finding] = []
    if not is_declarant:
        who = ", ".join(declarants)
        findings.append(
            _block(
                "HOT002",
                f"@{author} não pode declarar hotfix (declarantes: {who}).",
                "Peça a um declarante para abrir o PR, ou use o fluxo normal.",
                "autor do PR",
            )
        )
    return [*findings, *_incident(title or "", required), *_patch_only(title or "")]


def overdue_finding(records: Sequence[HotfixRecord], block: bool) -> Finding | None:
    """HOT005: pós-mortem vencido. ``block`` no PR de hotfix novo; aviso nos demais."""
    if not records:
        return None
    names = ", ".join(
        f"{r.number} ({r.incident}, prazo {r.posmortem_due:%d/%m %H:%M} UTC)" for r in records
    )
    message = f"pós-mortem vencido do(s) hotfix(es) {names}."
    if block:
        message += " Nenhum hotfix novo entra até o pós-mortem ser registrado."
    return Finding(
        "HOT005",
        Severity.BLOCK if block else Severity.WARN,
        FindingClass.POLICY,
        message,
        "Abra um PR que só preenche posmortem_url (https://...) em .hermes/hotfix/<N>.yml.",
        ".hermes/hotfix/",
        False,
    )


def approval_finding(number: int, approvers: Sequence[str], declarant: str) -> Finding:
    """HOT006: o PR urgente ainda não tem aprovação válida."""
    return _block(
        "HOT006",
        f"hotfix aguardando aprovação de {', '.join(approvers)}; não contam o autor deste PR "
        f"nem quem declarou o hotfix (@{declarant}).",
        "Peça a revisão a um aprovador de hotfix; o CI reavalia sozinho.",
        f"PR #{number}",
    )


def _only_posmortem_filled(base: Mapping[str, Any], head: Mapping[str, Any]) -> bool:
    rest_base = {k: v for k, v in base.items() if k != _POSMORTEM}
    rest_head = {k: v for k, v in head.items() if k != _POSMORTEM}
    url = head.get(_POSMORTEM)
    return (
        rest_base == rest_head
        and not base.get(_POSMORTEM)
        and isinstance(url, str)
        and bool(_HTTPS_URL.match(url))
    )


def record_edit_finding(
    path: str, base: Mapping[str, Any] | None, head: Mapping[str, Any] | None
) -> Finding | None:
    """HOT007: num PR comum, o registro só muda para preencher ``posmortem_url`` vazio."""
    if base is not None and head is not None and _only_posmortem_filled(base, head):
        return None
    return _block(
        "HOT007",
        f"{path}: o registro do hotfix é gerado pelo Hermes; aqui só vale preencher "
        "posmortem_url vazio com um link https://.",
        "Desfaça as outras mudanças. O registro não pode ser criado, apagado nem ter outro "
        "campo alterado à mão.",
        path,
    )


def integrity_finding(problem: str, location: str) -> Finding:
    """HOT008: o PR urgente não corresponde ao registro do hotfix."""
    return _block(
        "HOT008",
        f"PR de hotfix inválido: {problem}.",
        "Não edite o PR urgente à mão. Feche-o e refaça o hotfix pelo fluxo (branch hotfix/).",
        location,
    )


def config_finding(has_policy: bool, channel_on: bool, has_production: bool) -> Finding | None:
    """HOT009: política de hotfix escrita, mas sem efeito (aviso; o hotfix fica desligado)."""
    if not has_policy or (channel_on and has_production):
        return None
    missing = "o canal 'hotfix_pr' em ciclo.canais" if not channel_on else "ambiente de produção"
    return Finding(
        "HOT009",
        Severity.WARN,
        FindingClass.CONFIG,
        f"ciclo.hotfix está escrito, mas o hotfix está desligado: falta {missing}.",
        "Adicione o que falta ou remova o bloco ciclo.hotfix.",
        "hermes.yml",
        False,
    )
