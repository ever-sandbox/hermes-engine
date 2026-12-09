"""Promoção confirmada no ambiente antes de seguir (DPL001, ADR 0031).

O merge do PR de promoção só muda o git; o CD aplica depois. Antes do smoke, da próxima
promoção e da Release, o Hermes espera um GitHub Deployment ``success`` do commit (ou de um
descendente dele na ``main``) para o ambiente. ``failure``/``error`` ou prazo esgotado bloqueiam a
etapa e avisam; não há rollback automático: implantação não confirmada não prova que o app está
ruim. A execução falha, e a retomada (ADR 0028) reavalia no próximo push.
"""

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import partial

from hermes.adapters.git import GitError, GitRepo
from hermes.adapters.github import GitHubError
from hermes.adapters.github_prs import PullRequests
from hermes.contracts.org_config import DeployConfirmation
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.deployments import (
    DEPLOY_RULE,
    Deployment,
    Verdict,
    deployment_names,
    judge_targets,
)
from hermes.domain.notifications import failure
from hermes.domain.promotion import ORIGIN_FILE, EnvSpec, parse_overlay_path
from hermes.services.outbox import Outbox

__all__ = [
    "COMMENT_MARKER",
    "POLL_SECONDS",
    "Confirm",
    "Confirmation",
    "DeployAsk",
    "DeployWatch",
    "Gate",
    "MainLine",
    "deployed_targets",
    "deployment_gate",
    "wait_deployment",
    "with_org_deploy",
]

POLL_SECONDS = 15.0
"""Intervalo entre as consultas: o runner espera, mas não martela a API."""
COMMENT_MARKER = "<!-- hermes:implantacao -->"
_DENIED = frozenset({401, 403, 404})
_HINT = (
    "o job de entrega precisa de 'deployments: read' (atualize o caller com hermes init) e o CD "
    "precisa postar o GitHub Deployment"
)


def with_org_deploy(config: HermesRepoConfig, org: DeployConfirmation | None) -> HermesRepoConfig:
    """``ciclo.implantacao`` com o padrão da org nos campos que o repositório não escolheu."""
    if org is None:
        return config
    own = config.ciclo.implantacao or DeployConfirmation()
    merged = DeployConfirmation(
        confirmar=org.confirmar if own.confirmar is None else own.confirmar,
        prazo_minutos=org.prazo_minutos if own.prazo_minutos is None else own.prazo_minutos,
    )
    ciclo = config.ciclo.model_copy(update={"implantacao": merged})
    return config.model_copy(update={"ciclo": ciclo})


@dataclass
class MainLine:
    """A ``main`` que vale para a confirmação: o CD aplica a ponta, que anda durante a espera."""

    repo: GitRepo
    tip: str
    refresh: Callable[[], str] | None = None
    """Busca a ponta de novo (o commit do CD pode ser mais novo que o checkout)."""
    asked: set[str] = field(default_factory=set)

    def covers(self, commit: str, sha: str) -> bool:
        """O deployment de ``sha`` leva o ``commit``? (ele mesmo ou um descendente na ``main``)"""
        if sha == commit:
            return True
        if not self._known(sha) and not self._fetched(sha):
            return False
        return self.repo.is_ancestor(commit, sha) and self.repo.is_ancestor(sha, self.tip)

    def _fetched(self, sha: str) -> bool:
        """Commit que o checkout não conhece: busca a ``main`` uma vez por commit."""
        if self.refresh is None or sha in self.asked:
            return False
        self.asked.add(sha)
        try:
            self.tip = self.refresh()
        except GitError:
            return False
        return self._known(sha)

    def _known(self, sha: str) -> bool:
        try:
            self.repo.resolve(sha)
        except GitError:
            return False
        return True


@dataclass(frozen=True)
class DeployWatch:
    """Como ler os Deployments e esperar (injetado: os testes não dormem)."""

    read: Callable[[Sequence[str], Callable[[str], bool]], list[Deployment]]
    covers: Callable[[str, str], bool]
    """(commit promovido, commit do deployment) -> conta?"""
    merged_at: Callable[[str], float]
    """Quando o commit entrou na ``main`` (o prazo conta daí)."""
    sleep: Callable[[float], None] = time.sleep
    now: Callable[[], float] = time.time
    interval: float = POLL_SECONDS


@dataclass(frozen=True)
class DeployAsk:
    """O que confirmar: o commit, o ambiente, os targets e o prazo."""

    env: str
    commit: str
    targets: tuple[str, ...]
    minutes: int


@dataclass(frozen=True)
class Confirmation:
    """Resultado da espera: confirmada?, a linha do log e o deployment que decidiu."""

    ok: bool
    line: str
    deployment: Deployment | None = None
    failed: bool = False
    """O CD informou ``failure``/``error`` (``False`` com ``ok`` falso: prazo ou leitura)."""


Confirm = Callable[[EnvSpec, str, tuple[str, ...]], Confirmation]
"""(ambiente, commit, targets) -> confirmação."""


def _where(ask: DeployAsk) -> str:
    what = f" ({', '.join(ask.targets)})" if ask.targets else ""
    return f"{ask.env}{what}"


def _failed(ask: DeployAsk, found: Deployment | None) -> str:
    state = found.state if found is not None else "failure"
    said = f": {found.description}" if found is not None and found.description else ""
    link = f" {found.url}" if found is not None and found.url else ""
    return (
        f"{DEPLOY_RULE} {_where(ask)}: o CD informou '{state}' na implantação de "
        f"{ask.commit[:7]}{said}{link}. Nada segue; corrija o ambiente e rode de novo a entrega"
    )


def _expired(ask: DeployAsk, found: Deployment | None, problem: str) -> str:
    seen = f" (último estado: {found.state or 'sem estado'})" if found is not None else ""
    why = f"; última leitura falhou: {problem}" if problem else ""
    return (
        f"{DEPLOY_RULE} {_where(ask)}: a implantação de {ask.commit[:7]} não foi confirmada em "
        f"{ask.minutes} min{seen}{why}. Nada segue (sem rollback automático): confira o CD; a "
        "próxima execução na main reavalia"
    )


def wait_deployment(watch: DeployWatch, ask: DeployAsk) -> Confirmation:
    """Consulta a cada ``interval`` até confirmar, falhar ou o prazo (contado do merge) acabar."""
    limit = ask.minutes * 60
    deadline = min(watch.merged_at(ask.commit) + limit, watch.now() + limit)
    names = deployment_names(ask.env, ask.targets)
    covers = partial(watch.covers, ask.commit)
    problem = ""
    while True:
        try:
            found = watch.read(names, covers)
        except GitHubError as exc:
            if exc.status in _DENIED:
                line = f"{DEPLOY_RULE} {ask.env}: sem acesso aos Deployments ({exc}); {_HINT}"
                return Confirmation(False, line)
            found, problem = [], str(exc)[:200]
        verdict, decided = judge_targets(found, ask.env, ask.targets, covers)
        if verdict is Verdict.CONFIRMED:
            line = f"implantação de {ask.commit[:7]} confirmada em {_where(ask)}"
            return Confirmation(True, line, decided)
        if verdict is Verdict.FAILED:
            return Confirmation(False, _failed(ask, decided), decided, failed=True)
        left = deadline - watch.now()
        if left <= 0:
            return Confirmation(False, _expired(ask, decided, problem), decided)
        watch.sleep(min(watch.interval, left))


def deployed_targets(changed: Sequence[str], env: str) -> tuple[str, ...]:
    """Targets cujo manifesto do ambiente o commit mudou (o ``hermes-origem.yaml`` não vai ao
    cluster: só ele mudado não gera implantação)."""
    found = {
        parsed[0]
        for path in changed
        if not path.endswith("/" + ORIGIN_FILE)
        and (parsed := parse_overlay_path(path)) is not None
        and parsed[1] == env
    }
    return tuple(sorted(found))


@dataclass(frozen=True)
class Gate:
    """Pode seguir? E as linhas para o log."""

    open: bool
    lines: list[str]


def deployment_gate(
    prs: PullRequests,
    outbox: Outbox,
    confirm: Confirm | None,
    env: EnvSpec,
    head: tuple[str, Sequence[str]],
) -> Gate:
    """Espera a confirmação, se o ambiente pede; bloqueado, avisa (Teams e o PR do merge)."""
    commit, changed = head
    targets = deployed_targets(changed, env.name)
    if not env.deploy.confirm or confirm is None or not targets:
        return Gate(True, [])
    result = confirm(env, commit, targets)
    if result.ok:
        return Gate(True, [result.line])
    outbox.add(failure(f"implantação em {env.name}", result.line, targets))
    return Gate(False, [f"⚠ {result.line}", *_comment(prs, commit, result.line)])


def _comment(prs: PullRequests, commit: str, line: str) -> list[str]:
    """O aviso no PR cujo merge gerou o commit; falhar aqui não muda nada."""
    try:
        number = prs.pr_for_commit(commit)
        if number is None:
            return []
        body = f"{COMMENT_MARKER}\n**Implantação não confirmada.** {line}\n"
        prs.upsert_comment(number, COMMENT_MARKER, body)
    except GitHubError as exc:
        return [f"⚠ aviso no PR do merge não enviado: {str(exc)[:120]}"]
    return []
