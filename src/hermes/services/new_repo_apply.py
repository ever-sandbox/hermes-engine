"""``hermes novo --apply``: cria o repositório no GitHub, seguro desde o primeiro commit.

Ordem (ADR 0038):

1. cria o repositório (privado ou interno, sem auto-init) com merge só por squash;
2. grava o primeiro commit, único, na ``main``;
3. liga secret scanning com push protection, alertas do Dependabot e correções automáticas;
4. abre o PR no ``.github`` que acrescenta o repositório a ``governanca.repositorios``: o merge
   desse PR é o aceite, e a governança diária aplica ruleset, fila de merge e environments.

Pode rodar de novo depois de uma falha no meio: repositório vazio recebe o commit; repositório
com o commit do Hermes não é tocado; repositório com outro conteúdo é erro (nunca sobrescreve).
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.adapters.github_commits import root_commit
from hermes.adapters.github_prs import PullRequests
from hermes.contracts.new_repo import NewRepoSpec
from hermes.domain.new_repo import add_repository
from hermes.services.org_setup import (
    MERGE_SETTINGS,
    ORG_FILE,
    PRIVATE_PLAN_DETAIL,
    enable_security,
    rulesets_blocked_by_plan,
)

__all__ = [
    "BOOTSTRAP_MESSAGE",
    "COMMIT_MESSAGE",
    "Applied",
    "apply_new_repo",
    "governance_branch",
    "missing_teams",
    "taken_images",
]

COMMIT_MESSAGE = "chore: repositório criado pelo Hermes"
BOOTSTRAP_MESSAGE = "chore: repositório criado pelo Hermes (inicializando)"
"""Commit provisório: a Git Data API não escreve em repositório vazio. O commit definitivo, sem
pai, substitui este na ``main`` (o histórico fica com um commit só)."""
PLATFORM_TEAMS = ("devops", "sre", "banco-de-dados")


@dataclass
class Applied:
    """O que o ``--apply`` fez (ou encontrou feito) e os avisos."""

    repo_url: str = ""
    commit: str = ""
    governance_pr: str = ""
    lines: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def log(self, line: str) -> None:
        """Registra um passo."""
        self.lines.append(line)


def governance_branch(spec: NewRepoSpec) -> str:
    """Branch do PR de governança no ``.github`` (``hermes/`` = o Hermes pode limpá-la)."""
    return f"hermes/novo-{spec.nome}"


def _head(gh: GitHubClient, slug: str, branch: str) -> tuple[str, str] | None:
    """(SHA, mensagem) do último commit da branch padrão; ``None`` se o repositório está vazio."""
    try:
        ref = gh.get(f"/repos/{slug}/git/ref/heads/{branch}")
    except GitHubError as exc:
        if exc.status == 409:  # "Git Repository is empty."
            return None
        raise
    if not isinstance(ref, dict):
        return None
    sha = str(ref["object"]["sha"])
    commit = gh.call("GET", f"/repos/{slug}/git/commits/{sha}")
    return sha, str(commit.get("message", ""))


def taken_images(gh: GitHubClient, org: str, spec: NewRepoSpec) -> list[str]:
    """Targets cujo nome de imagem (``<registry>/<ID>``) já é pacote de outro repositório da org.

    O registry é um só para a org: o build na main do repositório novo levaria 403 no push (ou
    misturaria as imagens de dois produtos). Pacote ilegível conta como livre."""
    slug = f"{org}/{spec.nome}".lower()
    taken = []
    for target in spec.planned_targets():
        try:
            found = gh.get(f"/orgs/{org}/packages/container/{target.id}")
        except GitHubError:
            continue
        owner = str(((found or {}).get("repository") or {}).get("full_name") or "")
        if owner and owner.lower() != slug:
            taken.append(f"{target.id} ({owner})")
    return taken


def _create(gh: GitHubClient, spec: NewRepoSpec, org: str, out: Applied) -> dict[str, object]:
    slug = f"{org}/{spec.nome}"
    info = gh.get(f"/repos/{slug}")
    if isinstance(info, dict):
        out.log(f"repositório {slug} já existe: continua de onde parou")
        return info
    if taken := taken_images(gh, org, spec):
        msg = (
            f"imagem já publicada por outro repositório da org: {', '.join(taken)}. O ID do "
            "target é o nome da imagem no registry da org; escolha outro nome (ou um bounded "
            "context, que vira prefixo do ID) e peça de novo"
        )
        raise ValueError(msg)
    body = {
        "name": spec.nome,
        "description": spec.descricao,
        "visibility": spec.visibilidade,
        "auto_init": False,
        "has_wiki": False,
        "has_projects": False,
        **MERGE_SETTINGS,
    }
    created = gh.call("POST", f"/orgs/{org}/repos", body)
    out.log(f"repositório {slug} criado ({spec.visibilidade})")
    return dict(created)


def _push(gh: GitHubClient, slug: str, branch: str, tree: Mapping[str, str], out: Applied) -> None:
    head = _head(gh, slug, branch)
    message = head[1] if head else None
    if message is not None and message.startswith(COMMIT_MESSAGE) and message != BOOTSTRAP_MESSAGE:
        out.log(f"primeiro commit do Hermes já está na {branch}: nada a gravar")
        return
    if message is not None and message != BOOTSTRAP_MESSAGE:
        msg = (
            f"{slug} já tem conteúdo que não foi criado pelo Hermes: nada foi sobrescrito. "
            "Escolha outro nome ou apague o repositório."
        )
        raise ValueError(msg)
    if head is None:
        first = min(tree)
        gh.write_file(slug, first, tree[first], BOOTSTRAP_MESSAGE)
        head = _head(gh, slug, branch)
    sha = root_commit(gh, slug, tree, COMMIT_MESSAGE)
    ref = f"/repos/{slug}/git/refs/heads/{branch}"
    try:
        gh.call("PATCH", ref, {"sha": sha, "force": True})
    except GitHubError as exc:
        if head is None:
            raise
        # Regra da org que proíbe force: o commit definitivo entra por cima do provisório.
        sha = root_commit(gh, slug, tree, COMMIT_MESSAGE, (head[0],))
        gh.call("PATCH", ref, {"sha": sha, "force": False})
        out.warnings.append(f"histórico com 2 commits (troca recusada: {exc})")
    out.commit = sha
    out.log(f"primeiro commit {sha[:7]} na {branch} ({len(tree)} arquivos)")


def _secure(gh: GitHubClient, slug: str, out: Applied, info: Mapping[str, object]) -> None:
    """Liga o que dá para ligar já; o que a org/plano não permite vira aviso, não erro."""
    actions = (
        (
            "merge só por squash, auto-merge e apagar branch",
            "PATCH",
            f"/repos/{slug}",
            MERGE_SETTINGS,
        ),
        ("alertas do Dependabot", "PUT", f"/repos/{slug}/vulnerability-alerts", None),
        (
            "correções automáticas do Dependabot",
            "PUT",
            f"/repos/{slug}/automated-security-fixes",
            None,
        ),
    )
    steps = [(label, partial(gh.call, method, path, body)) for label, method, path, body in actions]
    steps.insert(1, ("secret scanning + push protection", partial(enable_security, gh, slug, info)))
    for label, call in steps:
        try:
            call()
        except GitHubError as exc:
            out.warnings.append(f"{label}: não ligado ({exc}); a governança tenta de novo")
            continue
        out.log(f"ligado: {label}")


def missing_teams(gh: GitHubClient, org: str, teams: tuple[str, ...]) -> list[str]:
    """Times do CODEOWNERS que ainda não existem na org."""
    return [t for t in teams if gh.get(f"/orgs/{org}/teams/{t}") is None]


def _governance_pr(gh: GitHubClient, spec: NewRepoSpec, org: str, body: str, out: Applied) -> None:
    repo = f"{org}/.github"
    found = gh.read_file(repo, ORG_FILE)
    if found is None:
        out.warnings.append(f"{repo}:{ORG_FILE} não encontrado: acrescente o repositório à mão")
        return
    try:
        updated = add_repository(found[0], spec.nome)
    except ValueError as exc:
        out.warnings.append(f"{repo}:{ORG_FILE}: {exc}")
        return
    if updated == found[0]:
        out.log(f"{spec.nome} já está em governanca.repositorios")
        return
    prs, branch = PullRequests(gh, repo), governance_branch(spec)
    existing = prs.pr_for_branch(branch)
    if existing is not None and existing.state == "open":
        out.governance_pr = existing.url
        out.log(f"PR de governança já aberto: {existing.url}")
        return
    info = gh.get(f"/repos/{repo}") or {}
    base = str(info.get("default_branch") or "main")
    head = str(gh.call("GET", f"/repos/{repo}/git/ref/heads/{base}")["object"]["sha"])
    title = f"chore: governança do repositório {spec.nome}"
    write = prs.rewrite_branch if prs.branch_exists(branch) else prs.open_branch_with_files
    write(branch, head, {ORG_FILE: updated}, title)
    _, _, url = prs.create(branch, base, title, body)
    out.governance_pr = url
    out.log(f"PR de governança aberto: {url}")


def apply_new_repo(
    gh: GitHubClient,
    spec: NewRepoSpec,
    org: str,
    tree: Mapping[str, str],
    pr_body: Callable[[Sequence[str]], str],
) -> Applied:
    """Cria (ou termina de criar) o repositório e abre o PR de governança. ``pr_body`` recebe
    os times que faltam na org."""
    out = Applied()
    slug = f"{org}/{spec.nome}"
    info = _create(gh, spec, org, out)
    out.repo_url = str(info.get("html_url") or f"https://github.com/{slug}")
    _push(gh, slug, str(info.get("default_branch") or "main"), tree, out)
    _secure(gh, slug, out, info)
    if rulesets_blocked_by_plan(gh, slug, info):
        out.warnings.append(PRIVATE_PLAN_DETAIL)
    teams = (spec.team("squad"), spec.team("lead"), spec.team("release_manager"), *PLATFORM_TEAMS)
    absent = missing_teams(gh, org, teams)
    if absent:
        out.warnings.append(
            f"times que não existem na org (o CODEOWNERS cita): {', '.join(absent)}; crie-os"
        )
    _governance_pr(gh, spec, org, pr_body(absent), out)
    return out
