"""Linha de manutenção: ``release/<alvo>/X.Y`` (ou ``release/X.Y``, alvo na raiz; ADR 0026).

A linha nasce do commit de uma tag liberada da série X.Y e só recebe cherry-picks de correções
que já estão na ``main`` (upstream first), um PR por vez. Aqui ficam só fatos e regras puras;
quem lê o git e a API é ``services/maintenance``.
"""

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass

from hermes.domain.versioning import Version, commit_level, explicit_levels

__all__ = [
    "LINE_PREFIX",
    "MaintenanceLine",
    "VersionScope",
    "carries_fix",
    "downgrade_problem",
    "governs",
    "is_line_ref",
    "latest_in_series",
    "lines_on",
    "main_version",
    "parse_line",
    "parse_version",
    "patch_only",
    "upstream_shas",
]

LINE_PREFIX = "release/"
_LINE = re.compile(
    r"^release/(?:(?P<target>[A-Za-z0-9][A-Za-z0-9._-]*)/)?"
    r"(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)$"
)
_UPSTREAM = re.compile(r"\(cherry picked from commit ([0-9a-f]{40})\)")
_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
_GOVERNANCE = ("hermes.yml", ".hermes/waivers.yml", "CODEOWNERS", "docs/CODEOWNERS")


def lines_on(org: bool, repo: bool | None) -> bool:
    """Linhas ligadas: o ``hermes.yml`` (da main) vence; sem opinião, vale o padrão da org."""
    return org if repo is None else repo


@dataclass(frozen=True)
class MaintenanceLine:
    """Uma linha: a branch, o alvo (vazio = alvo na raiz do repositório) e a série X.Y."""

    branch: str
    target: str
    major: int
    minor: int

    @property
    def prefix(self) -> str:
        """Prefixo das tags do alvo (vazio na raiz)."""
        return f"{self.target}/" if self.target else ""

    @property
    def series(self) -> tuple[int, int]:
        """(major, minor) da linha."""
        return self.major, self.minor

    def owns(self, version: Version) -> bool:
        """A versão é da série da linha?"""
        return (version.major, version.minor) == self.series


def is_line_ref(branch: str | None) -> bool:
    """Branch reservada às linhas (o nome pode ainda ser inválido: veja ``parse_line``)."""
    return (branch or "").startswith(LINE_PREFIX)


def parse_line(branch: str | None) -> MaintenanceLine | None:
    """Linha a partir do nome da branch, ou ``None`` se o nome não segue o formato."""
    match = _LINE.match(branch or "")
    if match is None:
        return None
    return MaintenanceLine(
        str(branch), match["target"] or "", int(match["major"]), int(match["minor"])
    )


def parse_version(text: str | None) -> Version | None:
    """``X.Y.Z`` estável, ou ``None``."""
    match = _VERSION.match(text or "")
    return Version(int(match[1]), int(match[2]), int(match[3])) if match else None


def latest_in_series(
    tags: Iterable[str], line: MaintenanceLine, below: Version | None = None
) -> Version | None:
    """Maior versão liberada da MESMA série (nunca a maior global); ``below`` limita."""
    found = [
        v
        for t in tags
        if t.startswith(f"{line.prefix}v")
        and (v := parse_version(t[len(line.prefix) + 1 :])) is not None
        and line.owns(v)
        and (below is None or v < below)
    ]
    return max(found, default=None)


def upstream_shas(message: str) -> tuple[str, ...]:
    """Commits da main citados por ``git cherry-pick -x`` na mensagem."""
    return tuple(dict.fromkeys(_UPSTREAM.findall(message)))


def patch_only(message: str) -> bool:
    """Nada na mensagem pede MINOR/MAJOR, nem com rodapé ``Versao:`` rebaixando o nível."""
    return not explicit_levels(message) & {"minor", "major"}


def carries_fix(message: str, unit: str, units: Iterable[str]) -> bool:
    """O commit da linha sobe PATCH para o alvo (``Versao: <alvo>=nenhuma`` não vale)."""
    return commit_level(message, unit, tuple(units)) == "patch"


def governs(path: str) -> bool:
    """Arquivo de governança: na linha, precisa ser igual ao da main."""
    return path.startswith(".github/") or path in _GOVERNANCE


@dataclass(frozen=True)
class VersionScope:
    """O que a versão da main precisa saber quando as linhas estão ligadas."""

    merged: tuple[str, ...]
    """Tags alcançáveis pela main (as liberadas por linhas ficam de fora)."""
    every: tuple[str, ...]
    lines: Collection[str] = ()
    """Branches de linha que existem."""


def main_version(
    last: Version | None, level: str, scope: VersionScope, prefix: str, computed: Version
) -> Version:
    """Versão da main que não colide com as linhas: série com linha (ou com tag de linha) não
    recebe mais PATCH da main; a correção vira o MINOR seguinte."""
    if last is None or level != "patch":
        return computed
    line = MaintenanceLine("", prefix.rstrip("/"), last.major, last.minor)
    owned = any(
        (found := parse_line(b)) is not None and found.target == line.target and found.owns(last)
        for b in scope.lines
    )
    newest = latest_in_series(scope.every, line)
    return last.bump("minor") if owned or (newest is not None and newest > last) else computed


def downgrade_problem(line: MaintenanceLine, production: str | None, new: Version) -> str | None:
    """Por que a linha não pode ir para produção a partir da versão atual (``None`` = pode)."""
    current = parse_version(production)
    if current is None:
        return (
            "a versão atual da produção é desconhecida (hermes-origem.yaml sem versão); o Hermes "
            "não entrega sem saber que não é um rebaixamento"
        )
    if current > new:
        return (
            f"a produção está em {current}, maior que {new}: entregar a linha {line.branch} "
            "rebaixaria a produção"
        )
    if not line.owns(current):
        return f"a produção está em {current}, fora da série {line.major}.{line.minor} da linha"
    if current == new:
        return f"a produção já está em {current}"
    return None
