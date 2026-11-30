"""Para onde vai cada aviso (ADR 0025): org → repo → target, campo a campo.

Cada nível (``NoticePrefs``) pode ligar/desligar, escolher eventos e escolher o canal. O mais
específico vence; ``ligado: false`` em qualquer nível desliga dali para baixo. Um aviso que
toca vários targets com canais diferentes vira um card por canal, cada um só com os seus
targets. Os canais são só nomes; as URLs ficam nos secrets (``adapters/teams``).
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field

from hermes.domain.notifications import ALL_EVENTS, Notice, NoticeEvent, NoticePrefs

__all__ = ["DEFAULT_CHANNEL", "Route", "Routing", "target_key", "unknown_target_keys"]

DEFAULT_CHANNEL = "padrao"
"""Canal sem nome: o secret ``HERMES_TEAMS_WEBHOOK``."""


@dataclass(frozen=True)
class Route:
    """Canal e eventos que valem para um target (ou para o repositório inteiro)."""

    channel: str
    events: frozenset[NoticeEvent]


def target_key(target: str, keys: Iterable[str]) -> str | None:
    """Chave de ``targets`` que vale para o target: o ID exato ou o contexto mais longo.

    Contexto é um prefixo do ID seguido de ``-`` (``loja`` vale para ``loja-api`` e
    ``loja-worker``, os subtargets do bounded context ``loja``).
    """
    found = [k for k in keys if target == k or target.startswith(k + "-")]
    return max(found, key=len) if found else None


def unknown_target_keys(keys: Iterable[str], targets: Collection[str]) -> list[str]:
    """Chaves que não são o ID nem o contexto de nenhum target descoberto."""
    return sorted(k for k in keys if not any(target_key(t, [k]) for t in targets))


@dataclass(frozen=True)
class Routing:
    """Preferências da org, do repo (opcional) e por target/contexto do monorepo."""

    org: NoticePrefs = field(default_factory=NoticePrefs)
    repo: NoticePrefs | None = None
    targets: Mapping[str, NoticePrefs] = field(default_factory=dict)

    def route(self, target: str | None = None) -> Route:
        """Rota de um target (``None`` = aviso do repositório inteiro)."""
        levels = [self.org, *([self.repo] if self.repo is not None else [])]
        key = target_key(target, self.targets) if target is not None else None
        if key is not None:
            levels.append(self.targets[key])
        channel = next((p.channel for p in reversed(levels) if p.channel), DEFAULT_CHANNEL)
        if not all(p.on for p in levels):
            return Route(channel, frozenset())
        chosen = next((p.events for p in reversed(levels) if p.events is not None), None)
        return Route(channel, ALL_EVENTS if chosen is None else frozenset(chosen))

    def events(self) -> frozenset[NoticeEvent]:
        """Eventos ligados em algum lugar (repo ou algum target)."""
        found = set(self.route().events)
        for key in self.targets:
            found |= self.route(key).events
        return frozenset(found)

    def split(self, notice: Notice) -> list[tuple[str, Notice]]:
        """(canal, aviso) de cada card a enviar; mesmo canal = um card só."""
        if not notice.items:
            route = self.route()
            return [(route.channel, notice)] if notice.event in route.events else []
        by_channel: dict[str, set[str]] = {}
        for target in notice.targets:
            route = self.route(target)
            if notice.event in route.events:
                by_channel.setdefault(route.channel, set()).add(target)
        return [(channel, notice.only(chosen)) for channel, chosen in by_channel.items()]
