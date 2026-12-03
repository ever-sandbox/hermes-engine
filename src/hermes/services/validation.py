"""Caso de uso ``hermes validate``: os contratos da cópia de trabalho estão corretos?"""

from datetime import date

from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.org_config import HermesOrgConfig, SecurityFloor, WaiverPolicy
from hermes.contracts.repo_config import Channel, HermesRepoConfig
from hermes.contracts.waivers import WaiversFile
from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.governance import WAIVERS_FILE, WaiverEntry, evaluate_waivers
from hermes.domain.hotfix_rules import config_finding
from hermes.domain.levels import resolve_security
from hermes.domain.maintenance_rules import config_finding as line_config_finding
from hermes.domain.notification_routing import unknown_target_keys
from hermes.domain.targets import discover_targets
from hermes.services.scaffold import CALLER_FILE
from hermes.services.snapshot import CONFIG_FILE

__all__ = ["config_error", "load_org", "validate_worktree"]


def config_error(rule_id: str, message: str, fix: str, location: str) -> Finding:
    """Achado de configuração inválida (código de saída 2)."""
    return Finding(rule_id, Severity.BLOCK, FindingClass.CONFIG, message, fix, location, False)


def load_org(text: str | None, source: str) -> tuple[SecurityFloor, WaiverPolicy]:
    """Pisos da org; sem arquivo, valem os padrões do contrato."""
    if text is None:
        return SecurityFloor(), WaiverPolicy()
    org = parse_contract(text, source, HermesOrgConfig)
    return org.seguranca, org.waivers


def _waiver_findings(tree: Worktree, policy: WaiverPolicy, today: date) -> list[Finding]:
    text = tree.read(WAIVERS_FILE)
    if text is None:
        return []
    parsed = parse_contract(text, WAIVERS_FILE, WaiversFile)
    entries = [WaiverEntry(w.regra, w.alvo, w.dono, w.criado, w.expira) for w in parsed.waivers]
    _, findings = evaluate_waivers(entries, today, policy.max_dias, policy.nunca_dispensaveis)
    return list(findings)


def validate_worktree(tree: Worktree, org_text: str | None, today: date) -> tuple[Finding, ...]:
    """Valida hermes.yml, waivers e o piso da org. Erro de contrato vira achado CFG."""
    text = tree.read(CONFIG_FILE)
    if text is None:
        return (config_error("CFG002", "hermes.yml não encontrado.", "Rode: hermes init", "."),)
    try:
        floor, policy = load_org(org_text, "hermes-org.yml")
        config = parse_contract(text, CONFIG_FILE, HermesRepoConfig)
        findings = _waiver_findings(tree, policy, today)
    except ContractError as exc:
        fix = "Corrija o campo indicado; veja schemas/*.schema.json."
        return (config_error("CFG001", str(exc), fix, CONFIG_FILE),)
    security = resolve_security(
        floor.nivel_minimo, floor.modo_minimo, config.seguranca.nivel, config.seguranca.modo
    )
    return (
        *security.findings,
        *findings,
        *_hotfix_findings(config),
        *_line_findings(tree, config),
        *_notification_findings(tree, config),
        *_smoke_findings(tree, config),
    )


def _hotfix_findings(config: HermesRepoConfig) -> list[Finding]:
    cycle = config.ciclo
    found = config_finding(
        cycle.hotfix is not None,
        Channel.HOTFIX_PR in cycle.canais,
        any(e.producao for e in cycle.ambientes),
    )
    return [found] if found else []


def _line_findings(tree: Worktree, config: HermesRepoConfig) -> list[Finding]:
    """LIN009: linhas ligadas no hermes.yml, mas sem hotfix ou sem o gatilho no caller."""
    cycle = config.ciclo
    if not cycle.linhas_de_manutencao:
        return []
    missing: list[str] = []
    if cycle.hotfix is None or Channel.HOTFIX_PR not in cycle.canais:
        missing.append("o hotfix (ciclo.hotfix e o canal hotfix_pr)")
    if not _line_trigger(tree.read(CALLER_FILE) or ""):
        missing.append(f"'release/**' em push.branches de {CALLER_FILE}")
    return [line_config_finding(m) for m in missing]


def _notification_findings(tree: Worktree, config: HermesRepoConfig) -> list[Finding]:
    """CFG013: ``notificacoes.teams.targets`` com chave que não é target nem contexto."""
    teams = config.notificacoes.teams if config.notificacoes else None
    if teams is None or not teams.targets:
        return []
    try:
        ids = {t.id for t in discover_targets(tree.list_files())}
    except ValueError:  # ID duplicado: outro achado (plano) já explica
        return []
    unknown = unknown_target_keys(teams.targets, ids)
    if not unknown:
        return []
    message = (
        f"notificacoes.teams.targets: {', '.join(unknown)} não é ID de target nem contexto "
        "(prefixo do ID antes de '-') deste repositório."
    )
    fix = f"Use um dos targets: {', '.join(sorted(ids)) or '(nenhum descoberto)'}."
    return [config_error("CFG013", message, fix, CONFIG_FILE)]


def _smoke_findings(tree: Worktree, config: HermesRepoConfig) -> list[Finding]:
    """CFG014 (aviso): ambiente com ``smoke: true`` e nenhum target com check em ``alvos.smoke``."""
    envs = [e.nome for e in config.ciclo.ambientes if e.smoke]
    if not envs:
        return []
    try:
        ids = {t.id for t in discover_targets(tree.list_files())}
    except ValueError:  # ID duplicado: outro achado (plano) já explica
        return []
    if not ids or ids & set(config.alvos.smoke):
        return []
    return [
        Finding(
            "CFG014",
            Severity.WARN,
            FindingClass.CONFIG,
            f"smoke: true em {', '.join(envs)}, mas nenhum target tem check em alvos.smoke: o "
            "smoke passa sem testar nada.",
            "Declare alvos.smoke (ex.: "
            f"{sorted(ids)[0]}: {{porta: 8080, caminho: /health}}) ou tire smoke: true.",
            CONFIG_FILE,
            waivable=False,
        )
    ]


def _line_trigger(caller: str) -> bool:
    return any("release/**" in line.split("#", 1)[0] for line in caller.splitlines())
