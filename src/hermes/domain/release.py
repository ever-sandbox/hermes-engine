"""Candidata e aceite (UAT): o que vai para produção é um conjunto congelado e aceito.

- Candidata: manifesto imutável ``infra/releases/candidata-<N>.yaml`` com os digests do
  ambiente anterior que diferem dos de produção.
- Aceite: APPROVED no PR da candidata por quem pode aceitar (exceto quem abriu o PR). O registro
  ``infra/releases/aceite-candidata-<N>.yaml`` guarda o hash do manifesto, o PR e quem aceitou.
- Produção só recebe digest que está numa candidata aceita (ADR 0012).
- Etiqueta ``rc.<N>`` no registry, no mesmo digest de cada imagem da candidata (só rótulo: o
  deploy segue por digest). Antes do merge o número pode ser reaproveitado por uma candidata que
  substitui a anterior, e a etiqueta acompanha; com o manifesto na main, ela nunca mais muda.
"""

import hashlib
import posixpath
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from hermes.domain.overlay_images import ImageRef, migration_doc, migration_from_doc

__all__ = [
    "CRANE_IMAGE",
    "NEW_VERSION_HINT",
    "RELEASES_DIR",
    "Acceptance",
    "Candidate",
    "acceptance_path",
    "candidate_branch",
    "candidate_path",
    "differing_digests",
    "manifest_hash",
    "next_candidate_number",
    "parse_acceptance_path",
    "parse_candidate_path",
    "rc_tag",
    "rc_tag_args",
    "rc_tags",
    "version_taken",
]

RELEASES_DIR = "infra/releases"
CRANE_IMAGE = "gcr.io/go-containerregistry/crane:v0.22.1"
_CANDIDATE = re.compile(rf"^{re.escape(RELEASES_DIR)}/candidata-([1-9][0-9]*)\.yaml$")
_ACCEPTANCE = re.compile(rf"^{re.escape(RELEASES_DIR)}/aceite-candidata-([1-9][0-9]*)\.yaml$")

Digests = Mapping[str, ImageRef]  # alvo -> imagem da aplicação (e a de migração)

NEW_VERSION_HINT = (
    "mude o target num PR novo (fix: sobe patch, feat: minor; qualquer mudança nos arquivos dele "
    "sobe pelo menos patch)"
)
"""Como gerar uma versão nova quando a atual já foi liberada (ADR 0013)."""


def candidate_path(number: int) -> str:
    """Caminho do manifesto da candidata."""
    return posixpath.join(RELEASES_DIR, f"candidata-{number}.yaml")


def acceptance_path(number: int) -> str:
    """Caminho do registro de aceite da candidata."""
    return posixpath.join(RELEASES_DIR, f"aceite-candidata-{number}.yaml")


def parse_candidate_path(path: str) -> int | None:
    """Número da candidata, se o caminho é um manifesto."""
    match = _CANDIDATE.match(path)
    return int(match.group(1)) if match else None


def parse_acceptance_path(path: str) -> int | None:
    """Número da candidata, se o caminho é um registro de aceite."""
    match = _ACCEPTANCE.match(path)
    return int(match.group(1)) if match else None


def next_candidate_number(files: Iterable[str]) -> int:
    """Próximo número livre (sequencial, nunca reaproveitado depois do merge)."""
    numbers = [n for n in map(parse_candidate_path, files) if n is not None]
    return max(numbers, default=0) + 1


def candidate_branch(env: str, sha: str) -> str:
    """Branch do PR da candidata (o prefixo identifica candidatas anteriores do ambiente)."""
    return f"hermes/candidata-{env}-{sha[:7]}"


def rc_tag(number: int) -> str:
    """Etiqueta da candidata no registry."""
    return f"rc.{number}"


def rc_tags(number: int, version: str | None) -> list[str]:
    """Etiqueta da candidata numa imagem: ``vX.Y.Z-rc.<N>`` (sem versão, só ``rc.<N>``)."""
    return [f"v{version}-rc.{number}"] if version else [rc_tag(number)]


def rc_tag_args(image: str, digest: str, tag: str) -> list[str]:
    """``crane tag``: grava a etiqueta no digest sem baixar nem refazer a imagem."""
    return ["tag", f"{image}@{digest}", tag]


def version_taken(tagged: str | None, commit: str) -> bool:
    """A tag da versão já aponta para outro commit (a liberação compara o conteúdo, ADR 0033).

    ``tagged`` é o commit da tag ``<alvo>/vX.Y.Z`` (``None`` = ainda não existe). A mesma
    versão no mesmo commit é a mesma liberação (reexecução), não conflito.
    """
    return tagged is not None and tagged != commit


def manifest_hash(text: str) -> str:
    """sha256 do manifesto como está no repositório."""
    return hashlib.sha256(text.encode()).hexdigest()


def differing_digests(source: Digests, target: Digests) -> dict[str, ImageRef]:
    """Alvos cujo digest (da aplicação ou da migração) no ambiente de origem ainda não está no de
    destino."""
    return {t: ref for t, ref in sorted(source.items()) if target.get(t) != ref}


@dataclass(frozen=True)
class Candidate:
    """Manifesto da candidata: de onde vem, para onde vai e os digests congelados."""

    number: int
    source: str
    target: str
    commit: str
    digests: Mapping[str, ImageRef] = field(default_factory=dict)
    """Alvo -> imagem da aplicação e, se houver, a de migração (ADR 0037)."""
    versions: Mapping[str, str] = field(default_factory=dict)
    """Alvo -> versão SemVer do build (da origem do digest; ADR 0013)."""

    def to_doc(self) -> dict[str, Any]:
        """Documento YAML do manifesto (``banco`` só no target com imagem de migração)."""
        targets: dict[str, dict[str, Any]] = {}
        for t, ref in sorted(self.digests.items()):
            targets[t] = {"imagem": ref.image, "digest": ref.digest}
            if t in self.versions:
                targets[t]["versao"] = self.versions[t]
            targets[t] |= migration_doc(ref.migration)
        return {
            "candidata": self.number,
            "de": self.source,
            "para": self.target,
            "commit": self.commit,
            "alvos": targets,
        }

    @classmethod
    def from_doc(cls, doc: Mapping[str, Any]) -> "Candidate":
        """Lê o manifesto; campo ausente é erro (manifesto é gerado pelo Hermes)."""
        targets = doc["alvos"] or {}
        return cls(
            number=int(doc["candidata"]),
            source=str(doc["de"]),
            target=str(doc["para"]),
            commit=str(doc["commit"]),
            digests={t: _ref(v) for t, v in targets.items()},
            versions={t: str(v["versao"]) for t, v in targets.items() if v.get("versao")},
        )


def _ref(entry: Mapping[str, Any]) -> ImageRef:
    """Um target do manifesto; sem ``banco`` (manifesto antigo ou sem migração), só a aplicação."""
    migration = migration_from_doc(entry.get("banco"))
    return ImageRef(str(entry["imagem"]), str(entry["digest"]), migration)


@dataclass(frozen=True)
class Acceptance:
    """Registro do aceite: hash do manifesto aceito, PR e quem aceitou."""

    number: int
    manifest_sha256: str
    pr: int
    accepted_by: tuple[str, ...]

    def to_doc(self) -> dict[str, Any]:
        """Documento YAML do registro."""
        return {
            "candidata": self.number,
            "resultado": "aceita",
            "manifesto_sha256": self.manifest_sha256,
            "pr": self.pr,
            "aceita_por": list(self.accepted_by),
        }

    @classmethod
    def from_doc(cls, doc: Mapping[str, Any]) -> "Acceptance":
        """Lê o registro de aceite."""
        return cls(
            number=int(doc["candidata"]),
            manifest_sha256=str(doc["manifesto_sha256"]),
            pr=int(doc["pr"]),
            accepted_by=tuple(str(u) for u in doc.get("aceita_por", [])),
        )
