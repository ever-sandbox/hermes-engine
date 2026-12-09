"""SemVer por target a partir de Conventional Commits (padrão do legado, ADR 0013).

- Base: última tag estável do target, ``<alvo>/vX.Y.Z`` (monorepo) ou ``vX.Y.Z`` (target na
  raiz). Pré-releases (``-rc``) e as reconstruções ``+build.<N>`` antigas não contam.
- Commits desde a base que tocam o target: ``feat`` sobe MINOR, ``fix`` sobe PATCH, ``!`` ou
  ``BREAKING CHANGE`` sobe MAJOR. Versão é conteúdo (ADR 0033): mudou arquivo do target, sobe
  pelo menos PATCH, mesmo com ``chore:`` ou ``build:``. Sem tag, parte de 0.0.0 e nunca fica
  abaixo de 0.1.0.
- Commit que toca vários targets decide por target, nesta ordem:
  1. rodapé ``Versao: <alvo>=<major|minor|patch|nenhuma>``;
  2. escopo que nomeia o target (``feat(pix-api,receipt-kit): ...``) aplica o tipo;
  3. sem escopo, ou escopo que não é target (``fix(deps): ...``), o tipo vale para todos;
  4. target tocado fora dos escopos recebe ``patch`` se o commit é versionável.
- O squash usa título + corpo do PR (``PR_TITLE``/``PR_BODY``, ADR 0016): o título é o
  assunto e os rodapés vêm do corpo. Linhas ``* tipo(escopo): ...`` no corpo ainda contam como
  commits (compatível com squashes antigos com ``COMMIT_MESSAGES`` e com corpo escrito assim).
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

__all__ = [
    "LEVELS",
    "Version",
    "commit_level",
    "content_level",
    "explicit_levels",
    "latest_stable",
    "max_level",
    "next_version",
    "release_notes",
    "release_tag",
    "tag_prefix",
]

LEVELS = ("", "patch", "minor", "major")
_TYPES = frozenset(
    {"feat", "fix", "chore", "docs", "refactor", "test", "perf", "build", "ci", "style", "revert"}
)
_STABLE = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
_HEADER = re.compile(
    r"^(?:[*-]\s+)?(?P<type>[a-z]+)(?:\((?P<scope>[^)]*)\))?(?P<bang>!)?:\s", re.IGNORECASE
)
_TRAILER = re.compile(
    r"^Vers[aã]o:\s*(?P<unit>[A-Za-z0-9._/-]+)\s*=\s*(?P<level>major|minor|patch|nenhuma)\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True, order=True)
class Version:
    """Versão estável X.Y.Z."""

    major: int
    minor: int
    patch: int

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"

    def bump(self, level: str) -> "Version":
        """Sobe o nível pedido (``""`` mantém)."""
        if level == "major":
            return Version(self.major + 1, 0, 0)
        if level == "minor":
            return Version(self.major, self.minor + 1, 0)
        if level == "patch":
            return Version(self.major, self.minor, self.patch + 1)
        return self


def tag_prefix(target_id: str, at_root: bool) -> str:
    """Prefixo das tags do target: vazio para o target na raiz do repositório."""
    return "" if at_root else f"{target_id}/"


def release_tag(prefix: str, version: Version) -> str:
    """Tag Git e de imagem da versão liberada (sem o prefixo na imagem: use ``f"v{version}"``)."""
    return f"{prefix}v{version}"


def latest_stable(tags: Iterable[str], prefix: str) -> Version | None:
    """Maior ``<prefix>vX.Y.Z`` entre as tags; pré-releases e outros targets ficam de fora."""
    found = [
        Version(int(m[1]), int(m[2]), int(m[3]))
        for t in tags
        if t.startswith(prefix) and (m := _STABLE.fullmatch(t[len(prefix) :]))
    ]
    return max(found, default=None)


def next_version(last: Version | None, level: str) -> Version:
    """Próxima versão; sem tag anterior nunca fica abaixo de 0.1.0."""
    result = (last or Version(0, 0, 0)).bump(level)
    return max(result, Version(0, 1, 0)) if last is None else result


def max_level(levels: Iterable[str]) -> str:
    """Maior nível entre os pedidos."""
    return max(levels, key=LEVELS.index, default="")


def content_level(levels: Iterable[str]) -> str:
    """Nível de quem mudou o conteúdo do target: o maior pedido, nunca menos que PATCH.

    Uma versão é um conteúdo só (ADR 0033): ``chore:`` no Dockerfile também muda a imagem.
    Sem nenhum commit no target (``levels`` vazio), a versão fica.
    """
    found = list(levels)
    return max_level([*found, "patch"]) if found else ""


@dataclass(frozen=True)
class _Header:
    kind: str
    scopes: tuple[str, ...]
    breaking: bool

    @property
    def level(self) -> str:
        if self.breaking:
            return "major"
        return {"feat": "minor", "fix": "patch"}.get(self.kind, "")


_GITHUB_REVERT = re.compile(r'^Revert "')
"""Assunto do botão *Revert* do GitHub (``Revert "feat: x"``): é um ``revert``. O tipo de dentro
não conta (reverter um ``feat!`` não pede MAJOR); a mudança de conteúdo sobe PATCH (ADR 0033)."""


def _reverts(message: str) -> bool:
    """Assunto no formato do botão *Revert* do GitHub?"""
    return bool(_GITHUB_REVERT.match(message.strip()))


def _headers(message: str) -> list[_Header]:
    found: list[_Header] = []
    reverted = _reverts(message)
    for i, line in enumerate(message.strip().splitlines()):
        if i == 0 and reverted:
            found.append(_Header("revert", (), False))
            continue
        match = _HEADER.match(line.strip())
        if match and match["type"].lower() in _TYPES:
            scopes = tuple(s.strip() for s in (match["scope"] or "").split(",") if s.strip())
            found.append(_Header(match["type"].lower(), scopes, bool(match["bang"])))
    if found and "BREAKING CHANGE" in message and not reverted:
        found[0] = _Header(found[0].kind, found[0].scopes, True)
    return found


def _trailers(message: str) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for line in message.splitlines():
        match = _TRAILER.match(line.strip())
        if match:
            level = match["level"].lower()
            result.append((match["unit"], "" if level == "nenhuma" else level))
    return result


def _names(name: str, unit: str) -> bool:
    return name in (unit, unit.rsplit("/", 1)[-1])


def _sections(message: str) -> list[str]:
    lines = message.strip().splitlines()
    starts = [
        i
        for i, line in enumerate(lines)
        if i > 0
        and re.match(r"^[*-]\s", line.strip())
        and (m := _HEADER.match(line.strip()))
        and m["type"].lower() in _TYPES
    ]
    if not starts:
        return [message]
    ends = [*starts[1:], len(lines)]
    return ["\n".join(lines[a:b]) for a, b in zip(starts, ends, strict=True)]


def _section_level(message: str, unit: str, units: Sequence[str]) -> str:
    declared = [level for name, level in _trailers(message) if _names(name, unit)]
    if declared:
        return max_level(declared)
    found = _headers(message)
    own = [h for h in found if any(_names(s, unit) for s in h.scopes)]
    if own:
        return max_level(h.level for h in own)
    generic = [h for h in found if not any(_names(s, u) for s in h.scopes for u in units)]
    if generic:
        return max_level(h.level for h in generic)
    return "patch" if max_level(h.level for h in found) else ""


_TITLES = {"major": "Quebras de compatibilidade", "minor": "Novidades", "patch": "Correções"}


def _summary(section: str) -> str:
    first = section.strip().splitlines()[0].strip()
    match = _HEADER.match(first)
    return first[match.end() :].strip() if match else first


def release_notes(unit: str, units: Sequence[str], messages: Iterable[str]) -> str:
    """Notas da versão (CHANGELOG) do target: itens versionáveis agrupados por nível."""
    groups: dict[str, list[str]] = {level: [] for level in _TITLES}
    for message in messages:
        for section in _sections(message):
            level = _section_level(section, unit, units)
            if level:
                groups[level].append(_summary(section))
    parts = [
        f"### {_TITLES[level]}\n\n" + "\n".join(f"- {item}" for item in dict.fromkeys(items))
        for level, items in groups.items()
        if items
    ]
    return "\n\n".join(parts) or "Sem mudanças versionáveis (só build e configuração)."


def commit_level(message: str, unit: str, units: Sequence[str]) -> str:
    """Nível que um commit que tocou ``unit`` pede para ela (regras no topo do módulo)."""
    return max_level(_section_level(s, unit, units) for s in _sections(message))


def explicit_levels(message: str) -> frozenset[str]:
    """Todos os níveis que a mensagem pede, por cabeçalho ou rodapé, sem escolher um por alvo."""
    levels = [h.level for s in _sections(message) for h in _headers(s)]
    levels += [level for _, level in _trailers(message)]
    if "BREAKING CHANGE" in message and not _reverts(message):
        levels.append("major")
    return frozenset(levels)
