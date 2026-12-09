"""Garantias trunk-based (ADR 0035): branch curta, PR pequeno, main sempre liberável.

Puro: recebe os fatos do PR (idade da branch, linhas, estado da main) e devolve os achados.

- **TBD001** branch de vida longa: o commit mais antigo do PR (data de autoria) passou do limite.
- **TBD002** PR grande: linhas acrescentadas + removidas, sem os arquivos ignorados.
- **TBD003** main vermelha: o último ``Hermes CI`` decidido da main falhou, e o PR não é
  ``fix``/``revert``.

Entram em ``warn`` (aviso, não reprovam) e viram ``block`` por decisão da org. Não valem para os
PRs do próprio Hermes (``hermes/*``) nem para os das linhas ``release/*``; hotfix fica fora só
de TBD001. Cada regra tem um waiver repo-wide no ``.hermes/waivers.yml``.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from hermes.domain.commits import HERMES_BRANCH_PREFIX
from hermes.domain.deployments import cause_hint
from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.governance import WaiverEntry
from hermes.domain.hotfix import HOTFIX_BRANCH_PREFIX
from hermes.domain.waiving import waive_named, waiver_hint

__all__ = [
    "DEFAULT_IGNORE",
    "HERMES_SUBJECT",
    "TRUNK_WAIVERS",
    "MainState",
    "PrShape",
    "TrunkMode",
    "TrunkPolicy",
    "TrunkPrefs",
    "age_days",
    "counted_lines",
    "main_state",
    "resolve_trunk",
    "trunk_findings",
    "trunk_loosened",
    "waive_trunk",
]

DEFAULT_DAYS = 3
DEFAULT_LINES = 400
DEFAULT_IGNORE = (
    "**/*.lock",
    "**/package-lock.json",
    "**/pnpm-lock.yaml",
    "**/packages.lock.json",
    "**/go.sum",
    "**/generated/**",
)
"""Não contam no tamanho do PR: gerados por ferramenta, ninguém revisa linha a linha."""

TRUNK_WAIVERS = {"branch-longa": "TBD001", "pr-grande": "TBD002", "main-vermelha": "TBD003"}
"""Nome do waiver (``regra`` no ``.hermes/waivers.yml``) -> regra que ele dispensa."""

_FIXING = re.compile(r'^(?:(?:fix|revert)(?:\([^)]*\))?!?: |Revert ")')
"""``fix:``/``revert:`` ou o título do botão *Revert* do GitHub (``Revert "..."``)."""
_DAY = 86_400
HERMES_SUBJECT = "hermes:"
"""Assunto dos commits dos PRs do Hermes (promoção, candidata, rollback)."""


class TrunkMode(StrEnum):
    """Rigor de uma garantia: ``warn`` avisa, ``block`` reprova, ``desligado`` não avalia."""

    OFF = "desligado"
    WARN = "warn"
    BLOCK = "block"


_STRICTNESS = (TrunkMode.OFF, TrunkMode.WARN, TrunkMode.BLOCK)


@dataclass(frozen=True)
class TrunkPrefs:
    """Um nível da configuração (org ou repo). ``None`` = herda."""

    mode: TrunkMode | None = None
    max_days: int | None = None
    max_lines: int | None = None
    ignore: tuple[str, ...] | None = None
    red_main: TrunkMode | None = None


@dataclass(frozen=True)
class TrunkPolicy:
    """O que vale num repositório."""

    mode: TrunkMode = TrunkMode.WARN
    max_days: int = DEFAULT_DAYS
    max_lines: int = DEFAULT_LINES
    ignore: tuple[str, ...] = DEFAULT_IGNORE
    red_main: TrunkMode = TrunkMode.WARN


def resolve_trunk(*levels: TrunkPrefs | None) -> TrunkPolicy:
    """Do mais geral ao mais específico (org, repo): o mais específico vence, campo a campo."""
    policy = TrunkPolicy()
    for level in (lv for lv in levels if lv is not None):
        policy = TrunkPolicy(
            level.mode or policy.mode,
            policy.max_days if level.max_days is None else level.max_days,
            policy.max_lines if level.max_lines is None else level.max_lines,
            policy.ignore if level.ignore is None else level.ignore,
            level.red_main or policy.red_main,
        )
    return policy


def _glob(pattern: str) -> re.Pattern[str]:
    """Glob de caminho: ``**`` atravessa pastas, ``*`` e ``?`` não."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + r"\Z")


def counted_lines(numstat: Iterable[tuple[str, int | None]], ignore: Sequence[str]) -> int:
    """Linhas que contam no tamanho do PR (binário e ignorados ficam fora)."""
    patterns = [_glob(p) for p in ignore]
    return sum(
        n for path, n in numstat if n is not None and not any(p.match(path) for p in patterns)
    )


@dataclass(frozen=True)
class MainState:
    """O último ``Hermes CI`` decidido da main."""

    red: bool
    since: str | None = None
    """Primeiro commit vermelho da sequência atual (o culpado provável)."""
    culprit: str = ""
    """Assunto desse commit (``feat: ... (#12)``)."""
    causes: tuple[int, ...] = ()
    """Culpado do próprio Hermes (promoção que não implantou, DPL001): os PRs de código que ela
    levou. São eles que se revertem, não o commit da promoção."""


def main_state(history: Sequence[tuple[str, str, str | None]]) -> MainState | None:
    """Da ponta da main para trás, (commit, assunto, estado do ``Hermes CI``): o primeiro estado
    decidido vale; ``pending`` ou ausente é pulado. Nenhum decidido = ``None`` (não se sabe)."""
    decided = [
        (i, s) for i, (_, _, s) in enumerate(history) if s in {"success", "failure", "error"}
    ]
    if not decided:
        return None
    first, state = decided[0]
    if state == "success":
        return MainState(red=False)
    last = first
    for i, s in decided[1:]:
        if s == "success":
            break
        last = i
    sha, subject, _ = history[last]
    return MainState(red=True, since=sha, culprit=subject)


@dataclass(frozen=True)
class PrShape:
    """Os fatos do PR que as garantias olham."""

    title: str
    branch: str
    age_days: int | None
    """Dias desde o commit mais antigo do PR (``None``: o PR não tem commit próprio)."""
    lines: int
    main: MainState | None
    line_pr: bool = False
    """PR para uma linha ``release/*`` (ADR 0026)."""


def _severity(mode: TrunkMode) -> Severity:
    return Severity.BLOCK if mode is TrunkMode.BLOCK else Severity.WARN


def _note(mode: TrunkMode) -> str:
    if mode is TrunkMode.BLOCK:
        return ""
    return " (aviso: ainda não reprova; a org decide quando passa a bloquear)"


def _finding(rule: str, mode: TrunkMode, message: str, fix: str, where: str) -> Finding:
    return Finding(
        rule, _severity(mode), FindingClass.POLICY, message + _note(mode), fix, location=where
    )


def _long_branch(policy: TrunkPolicy, pr: PrShape) -> Finding | None:
    if pr.age_days is None or pr.age_days <= policy.max_days:
        return None
    fix = (
        "Integre na main em pedaços menores, pelo menos a cada "
        f"{policy.max_days} dia(s): o que não está pronto vai escondido atrás de uma feature "
        "flag. " + waiver_hint("branch-longa", "Planejado (ex.: migração grande)?")
    )
    message = f"branch com {pr.age_days} dias; o limite é {policy.max_days}"
    return _finding("TBD001", policy.mode, message, fix, f"branch {pr.branch}")


def _big_pr(policy: TrunkPolicy, pr: PrShape) -> Finding | None:
    if pr.lines <= policy.max_lines:
        return None
    fix = (
        "Divida o PR em partes que entram sozinhas (refatoração antes, comportamento depois) ou "
        "entregue atrás de uma feature flag. Arquivo gerado? Liste em 'trunk.ignorar'. "
        + waiver_hint("pr-grande")
    )
    message = f"PR com {pr.lines} linhas alteradas; o limite é {policy.max_lines}"
    return _finding("TBD002", policy.mode, message, fix, "PR")


def _red_main(policy: TrunkPolicy, pr: PrShape) -> Finding | None:
    main = pr.main
    if main is None or not main.red or _FIXING.match(pr.title):
        return None
    since = (main.since or "")[:7]
    culprit = f": {main.culprit}" if main.culprit else ""
    if main.culprit.startswith(HERMES_SUBJECT):
        # Promoção (ou rollback) do Hermes: reverter o commit dela deixa a causa na main.
        hint = cause_hint(main.causes)
        fix = f"Primeiro a main volta ao verde. {hint}. Depois atualize esta branch."
    else:
        fix = (
            "Primeiro a main volta ao verde: corrija com um PR 'fix: ...' ou desfaça com "
            f"'git revert {since}' num PR 'revert: ...' (ou o botão Revert do GitHub no PR que "
            "causou). Depois atualize esta branch."
        )
    message = f"a main está vermelha desde {since}{culprit}; só entram correções"
    return _finding("TBD003", policy.red_main, message, fix, "main")


def trunk_findings(policy: TrunkPolicy, pr: PrShape) -> list[Finding]:
    """TBD001 a TBD003 do PR, com as isenções (robô, linhas, hotfix)."""
    if pr.branch.startswith(HERMES_BRANCH_PREFIX) or pr.line_pr:
        return []
    checks = []
    if policy.mode is not TrunkMode.OFF:
        if not pr.branch.startswith(HOTFIX_BRANCH_PREFIX):
            checks.append(_long_branch(policy, pr))
        checks.append(_big_pr(policy, pr))
    if policy.red_main is not TrunkMode.OFF:
        checks.append(_red_main(policy, pr))
    return [f for f in checks if f is not None]


def waive_trunk(findings: Iterable[Finding], waivers: Iterable[WaiverEntry]) -> list[Finding]:
    """Rebaixa a informação os achados TBD com waiver ativo (sem ``alvo``: vale o repo todo)."""
    return waive_named(findings, waivers, TRUNK_WAIVERS)


def _looser(before: TrunkMode, after: TrunkMode) -> bool:
    return _STRICTNESS.index(after) < _STRICTNESS.index(before)


def trunk_loosened(before: TrunkPolicy, after: TrunkPolicy) -> list[str]:
    """O que o head afrouxa nas garantias (GOV010)."""
    found = []
    if _looser(before.mode, after.mode):
        found.append(f"trunk.modo de {before.mode} para {after.mode}")
    if _looser(before.red_main, after.red_main):
        found.append(f"trunk.main_vermelha de {before.red_main} para {after.red_main}")
    if after.max_days > before.max_days:
        found.append(f"aumenta a idade máxima da branch para {after.max_days} dias")
    if after.max_lines > before.max_lines:
        found.append(f"aumenta o tamanho máximo do PR para {after.max_lines} linhas")
    added = sorted(set(after.ignore) - set(before.ignore))
    if added:
        found.append(f"ignora no tamanho do PR: {', '.join(added)}")
    return found


def age_days(author_times: Sequence[int], now: int) -> int | None:
    """Dias inteiros desde o commit mais antigo."""
    return (now - min(author_times)) // _DAY if author_times else None
