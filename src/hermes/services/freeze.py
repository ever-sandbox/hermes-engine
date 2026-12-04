"""ENV001 no CI do PR: ambiente congelado na base não recebe mudança (``domain/freeze``).

O ``pausar`` vem do ``hermes.yml`` da branch base (ADR 0003): descongelar no próprio PR não
libera o PR. O ambiente de cada arquivo alterado sai de:

- overlay ``infra/kubernetes/kustomize/<alvo>/overlays/<env>/...``: o ``<env>`` do caminho;
- candidata ``infra/releases/candidata-<N>.yaml``: o campo ``para`` do manifesto;
- aceite ``infra/releases/aceite-candidata-<N>.yaml``: o ``para`` da candidata ``<N>``.
"""

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

from hermes.adapters.yaml_loader import ContractError, load_yaml, parse_contract
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.findings import Finding
from hermes.domain.freeze import PrIdentity, freeze_findings
from hermes.domain.promotion import parse_overlay_path
from hermes.domain.release import candidate_path, parse_acceptance_path, parse_candidate_path
from hermes.services.snapshot import CONFIG_FILE

__all__ = ["FreezeCheck", "frozen_environment_findings", "paused_in", "touched_environments"]

Reader = Callable[[str], str | None]


@dataclass(frozen=True)
class FreezeCheck:
    """O PR, o que ele muda e como ler a base e o head."""

    pr: PrIdentity
    changed: Sequence[str]
    read_base: Reader
    read_head: Reader
    rollback: Callable[[], bool] = lambda: False
    """O PR é um rollback do Hermes com prova? (só consultado com ambiente congelado)"""
    rendered: Sequence[tuple[str, str]] = ()
    """(diretório do overlay, ambiente) cujo render o PR muda sem tocar no overlay (ADR 0029)."""


def paused_in(read: Reader) -> tuple[str, ...]:
    """Ambientes em ``ciclo.entrega.pausar`` (sem ``hermes.yml`` válido, nenhum)."""
    text = read(CONFIG_FILE)
    if text is None:
        return ()
    try:
        config = parse_contract(text, f"{CONFIG_FILE} (base)", HermesRepoConfig)
    except ContractError:
        return ()
    return tuple(config.ciclo.entrega.pausar)


def _candidate_target(check: FreezeCheck, number: int) -> str | None:
    path = candidate_path(number)
    text = check.read_head(path) or check.read_base(path)
    try:
        doc = load_yaml(text or "", path) or {}
    except ContractError:
        return None
    target = doc.get("para") if isinstance(doc, dict) else None
    return str(target) if target else None


def _environment_of(check: FreezeCheck, path: str) -> str | None:
    overlay = parse_overlay_path(path)
    if overlay is not None:
        return overlay[1]
    number = parse_candidate_path(path) or parse_acceptance_path(path)
    return _candidate_target(check, number) if number is not None else None


def touched_environments(check: FreezeCheck) -> Iterator[tuple[str, str]]:
    """(caminho, ambiente) de cada arquivo alterado que muda um ambiente."""
    for path in check.changed:
        env = _environment_of(check, path)
        if env is not None:
            yield path, env
    yield from check.rendered


def frozen_environment_findings(check: FreezeCheck) -> list[Finding]:
    """ENV001 por ambiente congelado na base que o PR altera."""
    paused = paused_in(check.read_base)
    if not paused:
        return []
    return freeze_findings(touched_environments(check), paused, check.rollback())
