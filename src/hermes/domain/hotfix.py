"""Hotfix: correção urgente que vai da ``main`` direto para produção (ADR 0020).

1. O dev abre um PR da branch ``hotfix/<nome>`` para a ``main`` (regras HOT001 a HOT005).
2. Depois do merge, o Hermes abre um PR urgente ``hermes: hotfix <N> para <prod>`` com os
   digests deste build só dos targets do hotfix e o registro ``.hermes/hotfix/<N>.yml``.
3. O PR urgente precisa de aprovação de quem está em ``hotfix.aprovadores`` (HOT006).
4. O pós-mortem é obrigatório até ``posmortem_ate``: preencher ``posmortem_url`` num PR comum.
"""

import posixpath
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from hermes.domain.freeze import PrIdentity
from hermes.domain.overlay_images import ImageRef, migration_doc, migration_from_doc

__all__ = [
    "HOTFIX_BRANCH_PREFIX",
    "HOTFIX_DIR",
    "HOTFIX_PR_BRANCH_PREFIX",
    "HOTFIX_TITLE_PREFIX",
    "HotfixRecord",
    "HotfixTarget",
    "hotfix_branch",
    "incident_key",
    "is_hermes_hotfix",
    "is_hotfix_branch",
    "is_hotfix_commit",
    "next_hotfix_number",
    "overdue_records",
    "parse_record_path",
    "parse_time",
    "record_path",
]

HOTFIX_BRANCH_PREFIX = "hotfix/"
"""Branch do PR em que o dev declara o hotfix."""
HOTFIX_PR_BRANCH_PREFIX = "hermes/hotfix-"
"""Branch do PR urgente que o Hermes abre depois do merge."""
HOTFIX_TITLE_PREFIX = "hermes: hotfix"
HOTFIX_DIR = ".hermes/hotfix"

_RECORD = re.compile(rf"^{re.escape(HOTFIX_DIR)}/([1-9][0-9]*)\.yml$")
_INCIDENT = re.compile(r"\[([A-Z][A-Z0-9]+-\d+)\]")
_HOTFIX_SUBJECT = re.compile(r"^(hermes|chore\(hermes\)): hotfix\b")


def record_path(number: int) -> str:
    """Caminho do registro do hotfix ``number``."""
    return posixpath.join(HOTFIX_DIR, f"{number}.yml")


def parse_record_path(path: str) -> int | None:
    """Número do hotfix, se o caminho é um registro."""
    match = _RECORD.match(path)
    return int(match.group(1)) if match else None


def next_hotfix_number(files: Iterable[str], taken: Iterable[int] = ()) -> int:
    """Próximo número livre: maior registro (ou número já em uso por PR aberto) + 1."""
    numbers = [n for n in map(parse_record_path, files) if n is not None]
    return max([*numbers, *taken], default=0) + 1


def hotfix_branch(number: int, sha: str) -> str:
    """Branch do PR urgente do hotfix ``number``."""
    return f"{HOTFIX_PR_BRANCH_PREFIX}{number}-{sha[:7]}"


def incident_key(title: str | None) -> str | None:
    """Chave do incidente no título (``[INC-123]`` vira ``INC-123``), ou ``None``."""
    match = _INCIDENT.search(title or "")
    return match.group(1) if match else None


def is_hotfix_branch(branch: str | None) -> bool:
    """PR em que o dev declara um hotfix."""
    return (branch or "").startswith(HOTFIX_BRANCH_PREFIX)


def is_hermes_hotfix(pr: PrIdentity) -> bool:
    """PR urgente aberto pelo Hermes: título e branch do Hermes, os dois juntos."""
    title, branch = (pr.title or "").strip(), pr.branch or ""
    return title.startswith(HOTFIX_TITLE_PREFIX) and branch.startswith(HOTFIX_PR_BRANCH_PREFIX)


def is_hotfix_commit(subject: str) -> bool:
    """Merge do PR urgente (título do PR ou mensagem do commit da branch)."""
    return bool(_HOTFIX_SUBJECT.match(subject))


def parse_time(value: object) -> datetime:
    """Data e hora ISO 8601; sem fuso, vale UTC."""
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class HotfixTarget:
    """Imagem que o hotfix leva para produção."""

    image: str
    digest: str
    version: str | None = None
    migration: tuple[str, str] | None = None
    """(imagem, digest) da imagem de migração do mesmo build (ADR 0037)."""

    @property
    def ref(self) -> ImageRef:
        """As imagens do target no formato dos overlays."""
        return ImageRef(self.image, self.digest, self.migration)


@dataclass(frozen=True)
class HotfixRecord:
    """Registro ``.hermes/hotfix/<N>.yml``: o que foi, quem declarou e o prazo do pós-mortem."""

    number: int
    incident: str
    declarant: str
    pr: int
    reason: str
    environment: str
    commit: str
    created_at: datetime
    posmortem_due: datetime
    targets: Mapping[str, HotfixTarget] = field(default_factory=dict)
    posmortem_url: str = ""
    line: str = ""
    """Linha de manutenção de onde a correção saiu (vazio = main; ADR 0026)."""
    upstream: tuple[str, ...] = ()
    """Commits da main que a linha trouxe por cherry-pick."""

    @classmethod
    def create(cls, number: int, merged_at: datetime, hours: int, **fields: Any) -> "HotfixRecord":
        """Registro novo com o prazo do pós-mortem contado a partir do merge."""
        due = merged_at + timedelta(hours=hours)
        return cls(number=number, created_at=merged_at, posmortem_due=due, **fields)

    @property
    def digests(self) -> dict[str, ImageRef]:
        """Alvo -> imagem da aplicação (e a de migração)."""
        return {t: v.ref for t, v in self.targets.items()}

    def overdue(self, now: datetime) -> bool:
        """Pós-mortem vencido: sem URL e passou do prazo."""
        return not self.posmortem_url and now > self.posmortem_due

    def to_doc(self) -> dict[str, Any]:
        """Documento YAML do registro."""
        targets: dict[str, dict[str, Any]] = {}
        for name, target in sorted(self.targets.items()):
            targets[name] = {"imagem": target.image, "digest": target.digest}
            if target.version:
                targets[name]["versao"] = target.version
            targets[name] |= migration_doc(target.migration)
        return {
            "hotfix": self.number,
            "incidente": self.incident,
            "declarante": self.declarant,
            "pr": self.pr,
            "motivo": self.reason,
            "ambiente": self.environment,
            "commit": self.commit,
            "criado_em": _iso(self.created_at),
            "posmortem_ate": _iso(self.posmortem_due),
            "posmortem_url": self.posmortem_url,
            **({"linha": self.line, "upstream": list(self.upstream)} if self.line else {}),
            "alvos": targets,
        }

    @classmethod
    def from_doc(cls, doc: Mapping[str, Any]) -> "HotfixRecord":
        """Lê o registro; campo ausente ou inválido levanta ``KeyError``/``ValueError``."""
        targets = doc.get("alvos") or {}
        return cls(
            number=int(doc["hotfix"]),
            incident=str(doc["incidente"]),
            declarant=str(doc["declarante"]),
            pr=int(doc["pr"]),
            reason=str(doc.get("motivo", "")),
            environment=str(doc["ambiente"]),
            commit=str(doc["commit"]),
            created_at=parse_time(doc["criado_em"]),
            posmortem_due=parse_time(doc["posmortem_ate"]),
            targets={
                str(t): HotfixTarget(
                    str(v["imagem"]),
                    str(v["digest"]),
                    str(v["versao"]) if v.get("versao") else None,
                    migration_from_doc(v.get("banco")),
                )
                for t, v in targets.items()
            },
            posmortem_url=str(doc.get("posmortem_url") or ""),
            line=str(doc.get("linha") or ""),
            upstream=tuple(str(u) for u in doc.get("upstream") or ()),
        )


def overdue_records(records: Iterable[HotfixRecord], now: datetime) -> list[HotfixRecord]:
    """Hotfixes com pós-mortem vencido, do mais antigo para o mais novo."""
    return sorted((r for r in records if r.overdue(now)), key=lambda r: r.number)
