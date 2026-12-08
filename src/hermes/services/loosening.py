"""GOV010: PR que afrouxa o ``ciclo`` (ou liga/renova o modo dev) pede um aprovador da org.

Os aprovadores de cada ambiente são escolhidos no próprio ``hermes.yml``: trocá-los num PR comum
tiraria da org o controle de quem libera produção. Aqui quem aprova vem só do ``hermes-org.yml``
(``aprovadores_padrao``), e o modo dev que vale é só o da org (ADR 0030).
"""

from collections.abc import Collection
from dataclasses import dataclass

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.repo_config import Channel, HermesRepoConfig
from hermes.domain.database import DatabasePrefs, resolve_database
from hermes.domain.deployments import DeployPrefs, resolve_check
from hermes.domain.findings import Finding
from hermes.domain.loosening import (
    CycleView,
    EnvView,
    HotfixView,
    loosened,
    loosening_finding,
)
from hermes.domain.maintenance import lines_on
from hermes.domain.trunk import TrunkPrefs, resolve_trunk
from hermes.services.approvals import approval_state, dev_hint
from hermes.services.four_eyes import Eyes

__all__ = ["LooseningCheck", "cycle_view", "loosening_findings"]


@dataclass(frozen=True)
class LooseningCheck:
    """O PR, os dois ``hermes.yml`` e o que vem da org."""

    number: int
    base: str | None
    head: str | None
    targets: Collection[str]
    """IDs de target que existem no head."""
    approvers: tuple[str, ...] = ()
    """``aprovadores_padrao`` da org (vazio = org ausente: qualquer revisor que não o autor)."""
    lines: bool = False
    """Padrão da org para as linhas de manutenção."""
    org_dev_mode: bool = False
    eyes: Eyes | None = None
    deploy: DeployPrefs | None = None
    """Padrão da org para a confirmação da implantação (ADR 0031)."""
    trunk: TrunkPrefs | None = None
    """Padrão da org para as garantias trunk-based (ADR 0035)."""
    database: DatabasePrefs | None = None
    """Padrão da org para as migrações de banco (ADR 0037)."""


def _hotfix(config: HermesRepoConfig) -> HotfixView | None:
    policy = config.ciclo.hotfix
    if policy is None or Channel.HOTFIX_PR not in config.ciclo.canais:
        return None
    return HotfixView(
        frozenset(policy.declarantes),
        frozenset(policy.aprovadores),
        policy.posmortem_horas,
        policy.exigir_incidente,
    )


def cycle_view(
    config: HermesRepoConfig,
    defaults: tuple[str, ...],
    lines: bool,
    deploy: DeployPrefs | None = None,
    trunk: TrunkPrefs | None = None,
    database: DatabasePrefs | None = None,
) -> CycleView:
    """Visão efetiva do ciclo, com os padrões da org aplicados."""
    envs = {}
    cycle = config.ciclo.implantacao.prefs() if config.ciclo.implantacao else None
    for env in config.ciclo.ambientes:
        approvers = env.aprovadores or defaults
        own = env.implantacao.prefs() if env.implantacao else None
        envs[env.nome] = EnvView(
            env.producao,
            env.smoke,
            frozenset(approvers),
            frozenset(env.aceite or approvers),
            env.promove_de,
            resolve_check(deploy, cycle, own).confirm,
        )
    dev = config.modo_dev
    return CycleView(
        envs,
        _hotfix(config),
        frozenset(config.ciclo.entrega.pausar),
        lines_on(lines, config.ciclo.linhas_de_manutencao),
        {t: bool(c.contem) for t, c in config.alvos.smoke.items()},
        dev.expira if dev is not None and dev.autoaprovacao else None,
        resolve_trunk(trunk, config.trunk.prefs() if config.trunk else None),
        resolve_database(database, config.banco.prefs() if config.banco else None),
    )


def _view(text: str | None, check: LooseningCheck) -> CycleView | None:
    try:
        config = parse_contract(text or "", "hermes.yml", HermesRepoConfig)
    except ContractError:
        return None  # CFG001/CFG002 já reprova (head) ou não há ciclo a afrouxar (base)
    return cycle_view(
        config, check.approvers, check.lines, check.deploy, check.trunk, check.database
    )


def loosening_findings(prs: PullRequests, check: LooseningCheck) -> list[Finding]:
    """GOV010 enquanto faltar a aprovação da org (vazio: nada afrouxa)."""
    base, head = _view(check.base, check), _view(check.head, check)
    if base is None or head is None:
        return []
    changes = loosened(base, head, check.targets)
    if not changes:
        return []
    dev = check.org_dev_mode
    state = approval_state(prs, check.number, check.approvers, dev, check.eyes)
    if state.valid:
        return []
    who = ", ".join(check.approvers) or "qualquer revisor"
    return [loosening_finding(changes, who, check.number, state.note, dev_hint(dev))]
