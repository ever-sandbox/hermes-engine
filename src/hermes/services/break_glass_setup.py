"""Time do quebra-vidro no ``hermes setup org`` (ADR 0036): acha o ID para o bypass do ruleset.

O comando não cria o time nem escolhe quem entra nele: isso é decisão da org (poucas pessoas,
de plantão). Sem o time, o ruleset fica sem bypass e o plano mostra o que fazer.
"""

from hermes.adapters.github import GitHubClient
from hermes.contracts.org_config import BreakGlass
from hermes.services.scaffold import BREAK_GLASS_CALLER_FILE
from hermes.services.setup_step import Step

__all__ = ["audit_caller", "emergency_team"]


def emergency_team(
    gh: GitHubClient, org: str, config: BreakGlass | None
) -> tuple[int | None, list[Step]]:
    """ID do time (``None`` = desligado ou não existe) e o passo que o plano mostra."""
    if config is None:
        return None, []
    target = f"time {config.time}"
    found = gh.get(f"/orgs/{org}/teams/{config.time}")
    if not isinstance(found, dict) or "id" not in found:
        how = (
            f"crie o time (gh api -X POST orgs/{org}/teams -f name={config.time} "
            "-f privacy=closed), ponha só as pessoas de plantão e rode de novo; até lá, "
            "o ruleset fica sem bypass"
        )
        return None, [Step("pendente", target, how)]
    return int(found["id"]), [Step("ok", target, "bypass no ruleset hermes-main (quebra-vidro)")]


def audit_caller(gh: GitHubClient, repo: str) -> list[Step]:
    """Sem o caller do quebra-vidro, o bypass passa sem issue de pós-mortem."""
    if gh.read_file(repo, BREAK_GLASS_CALLER_FILE) is not None:
        return []
    how = f"sem {BREAK_GLASS_CALLER_FILE}: o bypass não abre pós-mortem; rode hermes init no repo"
    return [Step("pendente", f"{repo} quebra-vidro", how)]
