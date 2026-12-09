"""Repositório novo pelo Hermes (``hermes novo``): layout, nomes e textos derivados do pedido.

Puro: recebe o pedido já validado (ou partes dele) e devolve caminhos, IDs e textos. Quem monta
a árvore de arquivos é ``services/new_repo``; quem fala com o GitHub é o comando.

O layout é o do padrão de monorepo (``domain/targets.py``):

- monorepo: ``apps/<categoria>/<nome>/`` (ID ``<nome>``) ou, num bounded context,
  ``apps/<categoria>/<bc>/<nome>/`` (ID ``<bc>-<nome>``);
- single: um target só, na raiz do repositório (ID ``root``).
"""

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from hermes.domain.targets import Stack, target_id

__all__ = [
    "KEBAB_PATTERN",
    "Owners",
    "PlannedTarget",
    "add_repository",
    "codeowners",
    "duplicate_ids",
    "java_package",
    "pascal",
    "stable_guid",
    "stacks_of",
    "target_path",
]

KEBAB_PATTERN = r"^[a-z][a-z0-9-]*[a-z0-9]$"
"""Nome em kebab-case: minúsculas, dígitos e hífens; começa com letra e não termina em hífen."""

_JAVA_KEYWORDS = frozenset(
    {
        "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char", "class",
        "const", "continue", "default", "do", "double", "else", "enum", "extends", "final",
        "finally", "float", "for", "goto", "if", "implements", "import", "instanceof", "int",
        "interface", "long", "native", "new", "package", "private", "protected", "public",
        "return", "short", "static", "strictfp", "super", "switch", "synchronized", "this",
        "throw", "throws", "transient", "try", "void", "volatile", "while", "true", "false",
        "null", "var", "record", "yield",
    }
)  # fmt: skip


@dataclass(frozen=True)
class PlannedTarget:
    """Um target do repositório novo: onde fica, como se chama e o que leva."""

    path: str
    """Diretório relativo à raiz; ``""`` no single repo."""
    stack: Stack
    banco: bool
    porta: int
    categoria: str = ""
    bc: str | None = None
    nome: str = ""

    @property
    def id(self) -> str:
        """ID global (o mesmo de ``domain/targets.py``)."""
        return target_id(self.path)

    @property
    def dir(self) -> str:
        """Diretório para usar em ``COPY`` e comandos: ``.`` na raiz."""
        return self.path or "."

    def file(self, relative: str) -> str:
        """Caminho de um arquivo do target, a partir da raiz do repositório."""
        return f"{self.path}/{relative}" if self.path else relative


def target_path(categoria: str, nome: str, bc: str | None) -> str:
    """Diretório do target no monorepo."""
    return "/".join(p for p in ("apps", categoria, bc, nome) if p)


def duplicate_ids(paths: Iterable[str]) -> list[str]:
    """IDs que aparecem mais de uma vez (IDs são únicos no monorepo)."""
    seen: set[str] = set()
    repeated: list[str] = []
    for path in paths:
        found = target_id(path)
        if found in seen and found not in repeated:
            repeated.append(found)
        seen.add(found)
    return repeated


def pascal(name: str) -> str:
    """``loja-api`` → ``LojaApi`` (namespaces e projetos .NET)."""
    return "".join(part[:1].upper() + part[1:] for part in name.split("-") if part)


def java_package(*names: str) -> str:
    """Pacote Java a partir de nomes kebab-case (sem hífens; palavra reservada ganha sufixo)."""
    parts = []
    for name in names:
        part = name.replace("-", "")
        parts.append(f"{part}app" if part in _JAVA_KEYWORDS else part)
    return ".".join(parts)


def stable_guid(*parts: str) -> str:
    """GUID estável (o mesmo pedido gera a mesma solução .NET)."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "hermes-novo:" + "/".join(parts))).upper()


@dataclass(frozen=True)
class Owners:
    """Times do repositório no formato ``@org/slug``."""

    org: str
    squad: str
    lead: str
    release_manager: str

    def at(self, slug: str) -> str:
        """Time qualificado pela org."""
        return f"@{self.org}/{slug}"


def codeowners(owners: Owners, monorepo: bool, banco: bool) -> str:
    """CODEOWNERS no padrão de monorepo. A última regra que casa com o caminho prevalece."""
    squad, lead = owners.at(owners.squad), owners.at(owners.lead)
    rm = owners.at(owners.release_manager)
    devops, sre, dba = owners.at("devops"), owners.at("sre"), owners.at("banco-de-dados")
    rules: list[tuple[str, str]] = [("*", devops if monorepo else f"{squad} {devops}")]
    if monorepo:
        rules.append(("/apps/", squad))
    if banco:
        rules.append(("/infra/database/", f"{squad} {dba} {devops}"))
    rules += [
        ("/infra/kubernetes/", f"{squad} {sre} {devops}"),
        ("/infra/releases/", rm),
        ("/docs/adr/", f"{lead} {devops}"),
        ("/hermes.yml", f"{devops} {lead}"),
        ("/.github/", f"{devops} {lead}"),
    ]
    width = max(len(path) for path, _ in rules) + 2
    header = (
        "# Quem revisa cada caminho (padrão de monorepo). A última regra que casa com o caminho\n"
        "# prevalece: mantenha as específicas depois das gerais. Times que ainda não existem no\n"
        "# GitHub aparecem como erro na aba do arquivo: crie-os antes do primeiro PR.\n"
    )
    return header + "".join(f"{path.ljust(width)}{who}\n" for path, who in rules)


_FLOW_LIST = re.compile(r"^(?P<lead>\s+repositorios:\s*\[)(?P<items>[^\]\n]*)(?P<tail>\].*)$")
_BLOCK_KEY = re.compile(r"^(?P<indent>\s+)repositorios:\s*(#.*)?$")
_BLOCK_ITEM = re.compile(r"^(?P<indent>\s+)-\s+(?P<name>[^\s#]+)")


def _flow(lines: list[str], index: int, repo: str) -> list[str] | None:
    match = _FLOW_LIST.match(lines[index])
    if match is None:
        return None
    items = [i.strip() for i in match["items"].split(",") if i.strip()]
    if repo in items:
        return lines
    joined = ", ".join([*items, repo])
    return [*lines[:index], f"{match['lead']}{joined}{match['tail']}", *lines[index + 1 :]]


def _block(lines: list[str], index: int, repo: str) -> list[str] | None:
    if _BLOCK_KEY.match(lines[index]) is None:
        return None
    last, indent = index, None
    for position in range(index + 1, len(lines)):
        item = _BLOCK_ITEM.match(lines[position])
        if item is None:
            break
        if item["name"] == repo:
            return lines
        last, indent = position, item["indent"]
    if indent is None:
        return None
    return [*lines[: last + 1], f"{indent}- {repo}", *lines[last + 1 :]]


def add_repository(text: str, repo: str) -> str:
    """``hermes-org.yml`` com ``repo`` em ``governanca.repositorios``, sem mexer no resto.

    Aceita a lista em linha (``[a, b]``) e em bloco (``- a``). Já presente, devolve igual.
    """
    lines = text.split("\n")
    section = next((i for i, line in enumerate(lines) if line.startswith("governanca:")), None)
    if section is None:
        msg = "hermes-org.yml sem o bloco 'governanca': acrescente o repositório à mão."
        raise ValueError(msg)
    for index in range(section + 1, len(lines)):
        line = lines[index]
        if line and not line[0].isspace() and not line.startswith("#"):
            break
        changed = _flow(lines, index, repo) or _block(lines, index, repo)
        if changed is not None:
            return "\n".join(changed)
    msg = "governanca.repositorios não encontrado (lista em linha ou em bloco); edite à mão."
    raise ValueError(msg)


def stacks_of(targets: Sequence[PlannedTarget]) -> tuple[Stack, ...]:
    """Stacks presentes, na ordem do enum (arquivos gerados estáveis)."""
    present = {t.stack for t in targets}
    return tuple(s for s in Stack if s in present)
