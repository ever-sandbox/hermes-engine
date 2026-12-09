"""Conventional Commits no título do PR.

O squash usa o título do PR como mensagem do commit na ``main``, e é dessa mensagem que sai a
versão SemVer de cada target (ADR 0013). Título fora do padrão = versão errada ou nenhuma.
"""

import re

from hermes.domain.findings import Finding, FindingClass, Severity

__all__ = ["CONVENTIONAL_TYPES", "HERMES_BRANCH_PREFIX", "title_finding", "valid_title"]

CONVENTIONAL_TYPES = (
    "feat",
    "fix",
    "docs",
    "style",
    "refactor",
    "perf",
    "test",
    "build",
    "ci",
    "chore",
    "revert",
)
HERMES_BRANCH_PREFIX = "hermes/"
"""PRs abertos pelo próprio Hermes (promoção, candidata, rollback) têm título próprio."""

_TITLE = re.compile(rf"^(?:{'|'.join(CONVENTIONAL_TYPES)})(?:\([A-Za-z0-9._/,-]+\))?!?: \S.*$")
_GITHUB_REVERT = re.compile(r'^Revert "(?P<inner>.+)"(?: \(#[1-9][0-9]*\))?$')
"""Título do botão *Revert* do GitHub: ``Revert "<título do PR revertido>"``."""


def valid_title(title: str) -> bool:
    """Conventional Commits, ou o ``Revert "<título válido>"`` do botão *Revert* do GitHub (o
    PR de bump e a dica do DPL001 mandam usar esse botão; revert de revert também vale)."""
    text = title.strip()
    while (match := _GITHUB_REVERT.match(text)) is not None:
        text = match["inner"].strip()
    return bool(_TITLE.match(text))


def title_finding(title: str | None, branch: str | None) -> Finding | None:
    """CMT001 quando o título do PR não segue Conventional Commits."""
    if title is None or (branch or "").startswith(HERMES_BRANCH_PREFIX):
        return None
    if valid_title(title):
        return None
    return Finding(
        rule_id="CMT001",
        severity=Severity.BLOCK,
        finding_class=FindingClass.POLICY,
        message=f"título do PR fora do padrão Conventional Commits: {title.strip()!r}",
        fix=(
            "edite o título do PR para '<tipo>(<target>): <descrição>', com tipo entre "
            f"{', '.join(CONVENTIONAL_TYPES)}; ex.: 'fix(loja-api): corrige o frete'. "
            "Use '!' depois do tipo para quebra de compatibilidade. O título do botão Revert "
            'do GitHub (Revert "<título>") também vale.'
        ),
        location="título do PR",
        waivable=False,
    )
