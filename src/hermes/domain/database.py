"""Migrações de banco (ADR 0037): o que vale para cada target, no padrão org → repo → target.

Puro: recebe as preferências de cada nível (``None`` = herda) e devolve a política efetiva.

- ``modo``: ``aplicar`` roda o ``liquibase update`` no Job do Argo CD; ``plano`` só gera o SQL
  (``updateSQL``) no log, sem tocar no banco; ``desligado`` não leva o Job. Padrão: ``plano``,
  o primeiro passo da adoção (item 7 do ADR): ninguém aplica sem decidir.
- ``regras``: rigor de DB001 a DB005 no PR (``warn`` avisa, ``block`` reprova). Afrouxar num PR
  é GOV010, como nas garantias trunk-based.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum

from hermes.domain.trunk import TrunkMode

__all__ = [
    "DEFAULT_TIMEOUT_MIN",
    "LIQUIBASE_ROOT",
    "TOOL",
    "DatabasePolicy",
    "DatabasePrefs",
    "DbMode",
    "TargetDatabase",
    "TargetDbPrefs",
    "database_loosened",
    "database_targets",
    "folder_owner",
    "resolve_database",
    "target_database",
]

TOOL = "liquibase"
LIQUIBASE_ROOT = "infra/database/liquibase/"
"""Uma pasta por target: ``infra/database/liquibase/<target>/``."""
DEFAULT_TIMEOUT_MIN = 15
_STRICTNESS = (TrunkMode.OFF, TrunkMode.WARN, TrunkMode.BLOCK)

Contexts = tuple[tuple[str, str], ...]
"""Ambiente -> ``--contexts`` do Liquibase, em ordem de ambiente."""


class DbMode(StrEnum):
    """O que o Job do banco faz no cluster."""

    APPLY = "aplicar"
    PLAN = "plano"
    OFF = "desligado"


@dataclass(frozen=True)
class DatabasePrefs:
    """Um nível da configuração (org ou repo). ``None`` = herda."""

    mode: DbMode | None = None
    timeout_min: int | None = None
    contexts: Contexts | None = None
    rules: TrunkMode | None = None


@dataclass(frozen=True)
class TargetDbPrefs:
    """``banco.alvos.<target>`` do ``hermes.yml``. ``None`` = herda o repositório."""

    changelog: str | None = None
    credentials: str | None = None
    """Secret do cluster com a credencial de migração (``segredo``)."""
    mode: DbMode | None = None
    timeout_min: int | None = None
    contexts: Contexts | None = None


@dataclass(frozen=True)
class DatabasePolicy:
    """O que vale num repositório."""

    tool: str = TOOL
    mode: DbMode = DbMode.PLAN
    timeout_min: int = DEFAULT_TIMEOUT_MIN
    contexts: Contexts = ()
    rules: TrunkMode = TrunkMode.WARN


def _merge(base: Contexts, over: Contexts | None) -> Contexts:
    """Chave a chave: o nível mais específico troca só os ambientes que cita."""
    merged = dict(base)
    merged.update(over or ())
    return tuple(merged.items())


def resolve_database(*levels: DatabasePrefs | None) -> DatabasePolicy:
    """Do mais geral ao mais específico (org, repo): o mais específico vence, campo a campo."""
    policy = DatabasePolicy()
    for level in (lv for lv in levels if lv is not None):
        policy = DatabasePolicy(
            TOOL,
            level.mode or policy.mode,
            policy.timeout_min if level.timeout_min is None else level.timeout_min,
            _merge(policy.contexts, level.contexts),
            level.rules or policy.rules,
        )
    return policy


@dataclass(frozen=True)
class TargetDatabase:
    """O banco de um target, já com os padrões aplicados."""

    target: str
    changelog: str
    credentials: str
    """Secret do cluster com a credencial de migração (nunca passa pelo git nem pelo Actions)."""
    mode: DbMode
    timeout_min: int
    contexts: Contexts

    def context(self, environment: str) -> str:
        """``--contexts`` do ambiente; sem mapa, o próprio nome do ambiente."""
        return dict(self.contexts).get(environment, environment)


def target_database(
    policy: DatabasePolicy, target: str, prefs: TargetDbPrefs | None = None
) -> TargetDatabase:
    """Padrões: ``infra/database/liquibase/<target>/changelog-master.xml`` e ``<target>-banco``."""
    own = prefs or TargetDbPrefs()
    return TargetDatabase(
        target,
        own.changelog or f"{LIQUIBASE_ROOT}{target}/changelog-master.xml",
        own.credentials or f"{target}-banco",
        own.mode or policy.mode,
        policy.timeout_min if own.timeout_min is None else own.timeout_min,
        _merge(policy.contexts, own.contexts),
    )


def folder_owner(path: str) -> str | None:
    """Target dono de um caminho (a pasta logo abaixo de ``infra/database/liquibase/``)."""
    if not path.startswith(LIQUIBASE_ROOT):
        return None
    owner, slash, _ = path.removeprefix(LIQUIBASE_ROOT).partition("/")
    return owner if slash and owner else None


def database_targets(
    policy: DatabasePolicy, files: Iterable[str], prefs: Mapping[str, TargetDbPrefs]
) -> tuple[TargetDatabase, ...]:
    """Targets com banco: os que têm a pasta (entram sozinhos) e os listados em ``alvos``."""
    found = {owner for owner in map(folder_owner, files) if owner}
    names = sorted(found | set(prefs))
    targets = (target_database(policy, name, prefs.get(name)) for name in names)
    return tuple(t for t in targets if t.mode is not DbMode.OFF)


def database_loosened(before: DatabasePolicy, after: DatabasePolicy) -> list[str]:
    """O que o head afrouxa nas regras de banco (GOV010)."""
    if _STRICTNESS.index(after.rules) < _STRICTNESS.index(before.rules):
        return [f"banco.regras de {before.rules} para {after.rules}"]
    return []
