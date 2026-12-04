"""Quarentena: o digest que um rollback tirou de um ambiente não volta sozinho (ADR 0028).

Não há arquivo de estado: a quarentena é calculada do histórico dos overlays na branch padrão.
Um PR não a apaga, porque não reescreve o histórico. Só a liberação
(``.hermes/quarentena/*.yml``, PR próprio e aprovado) tira um digest dela.
"""

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

__all__ = [
    "NO_QUARANTINE",
    "RELEASES_PREFIX",
    "Change",
    "Quarantine",
    "Rejected",
    "Released",
    "rejections",
    "release_name",
]

RELEASES_PREFIX = ".hermes/quarentena/"
Key = tuple[str, str]  # (target, ambiente)


@dataclass(frozen=True)
class Build:
    """Commit e hash de conteúdo do build de um digest, se a origem dizia."""

    commit: str | None = None
    content_hash: str | None = None


_UNKNOWN = Build()


@dataclass(frozen=True)
class Change:
    """Um commit que mudou o overlay de um target num ambiente."""

    commit: str
    key: Key
    digests: frozenset[str]
    """Digests do overlay depois do commit (vazio = overlay removido)."""
    built: Mapping[str, Build] = field(default_factory=dict)
    """Digest -> build, pela origem que valia **antes** deste commit."""
    restored: str | None = None
    """Hash de conteúdo pela origem que vale **depois** deste commit."""


@dataclass(frozen=True)
class Rejected:
    """Digest que um rollback tirou do ambiente."""

    target: str
    env: str
    digest: str
    rollback: str
    """Commit da main em que o rollback entrou."""
    built: str | None = None
    """Commit do build do digest, se a origem dizia."""
    content_hash: str | None = None
    """Conteúdo rejeitado: a imagem reconstruída dele também fica de fora. Vazio se a versão
    restaurada tem o mesmo conteúdo (o problema era da imagem, não do código)."""

    def describe(self) -> str:
        """Frase curta para PR e log."""
        return (
            f"{self.digest[:19]}… foi rejeitado em {self.env} pelo rollback {self.rollback[:7]} "
            "(quarentena)"
        )


@dataclass(frozen=True)
class Released:
    """Liberação mergeada na branch padrão."""

    target: str
    env: str
    digest: str
    rollback: str


def release_name(found: Rejected) -> str:
    """Caminho sugerido do arquivo de liberação."""
    slug = re.sub(r"[^a-z0-9]+", "-", f"{found.env}-{found.target}".lower()).strip("-")
    return f"{RELEASES_PREFIX}{slug}-{found.rollback[:7]}.yml"


def rejections(changes: Iterable[Change], voluntary: Callable[[str], bool]) -> list[Rejected]:
    """Digests rejeitados, do histórico em ordem (mais antigo primeiro).

    Rollback é o commit que tira um digest e volta só a digests que o overlay já teve, sem ser
    merge de promoção ou hotfix (``voluntary``: com o cache de conteúdo, uma promoção pode levar um
    digest que o ambiente já usou). Um digest que volta a entrar deixa de estar rejeitado: só entra
    com liberação (QUA001); nova rejeição dele gera outro registro.
    """
    current: dict[Key, frozenset[str]] = {}
    seen: dict[Key, set[str]] = {}
    found: dict[tuple[Key, str], Rejected] = {}
    for change in changes:
        key, new = change.key, change.digests
        old, past = current.get(key, frozenset()), seen.setdefault(key, set())
        back = bool(new) and new <= past and new != old
        for digest in new - old:
            found.pop((key, digest), None)
        if back and not voluntary(change.commit):
            for digest in old - new:
                build = change.built.get(digest, _UNKNOWN)
                content = build.content_hash if build.content_hash != change.restored else None
                found[key, digest] = Rejected(
                    key[0], key[1], digest, change.commit, build.commit, content
                )
        past |= new
        current[key] = new
    return list(found.values())


@dataclass(frozen=True)
class Quarantine:
    """Rejeições em vigor (as liberadas já saíram)."""

    active: tuple[Rejected, ...] = ()

    def find(
        self, env: str, target: str, digest: str, content_hash: str | None = None
    ) -> Rejected | None:
        """Rejeição deste digest (ou do mesmo conteúdo) neste ambiente, se houver."""
        here = [r for r in self.active if (r.env, r.target) == (env, target)]
        same = (r for r in here if r.digest == digest)
        rebuilt = (r for r in here if content_hash and r.content_hash == content_hash)
        return next(same, None) or next(rebuilt, None)

    def digests(self, env: str, target: str) -> frozenset[str]:
        """Digests do target rejeitados no ambiente."""
        return frozenset(r.digest for r in self.active if (r.env, r.target) == (env, target))

    def without(self, released: Iterable[Released]) -> "Quarantine":
        """Quarentena sem as rejeições liberadas (a liberação vale só para aquele rollback)."""
        free = {(r.env, r.target, r.digest, r.rollback) for r in released}
        kept = [r for r in self.active if (r.env, r.target, r.digest, r.rollback) not in free]
        return Quarantine(tuple(kept))


NO_QUARANTINE = Quarantine()
