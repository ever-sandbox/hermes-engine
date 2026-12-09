"""Verificação da linha de manutenção contra o git e a API (ADR 0026).

A mesma verificação roda em três momentos, sempre com a política da ``main``: no PR para a
linha, no push da linha (antes de publicar a imagem) e no PR urgente para a produção. Ela não
confia no que os checks anteriores disseram: refaz o histórico inteiro da linha.
"""

from dataclasses import dataclass, replace

from hermes import __version__
from hermes.adapters.git import GitError, GitRepo
from hermes.adapters.github_prs import PullRequests
from hermes.contracts.report import VersionInfo
from hermes.domain.branch_protection import protection_gaps
from hermes.domain.content_hash import closure, in_root_target
from hermes.domain.maintenance import (
    MaintenanceLine,
    carries_fix,
    governs,
    latest_in_series,
    parse_line,
    patch_only,
    upstream_shas,
)
from hermes.domain.maintenance_rules import Problem
from hermes.domain.targets import Target, owner_of
from hermes.domain.versioning import Version, release_tag
from hermes.services.snapshot import take_snapshot

__all__ = [
    "Change",
    "Line",
    "adapted",
    "change_problems",
    "engine_problem",
    "governance_problem",
    "history_problems",
    "line_next",
    "line_upstreams",
    "line_version",
    "open_line",
    "protection_problems",
]

_GOVERNANCE_PATHS = (".github", "hermes.yml", ".hermes/waivers.yml", "CODEOWNERS", "docs")
_HISTORY = 500


@dataclass(frozen=True)
class Line:
    """Linha resolvida numa revisão: alvo, alvos que entram na imagem e a main que a governa."""

    repo: GitRepo
    name: MaintenanceLine
    main: str
    """SHA da main (política e upstream)."""
    head: str
    """Commit da linha avaliado."""
    target: Target
    targets: tuple[Target, ...]
    included: frozenset[str]
    """O alvo e as dependências internas (o que pode mudar na linha)."""

    def at(self, head: str) -> "Line":
        """A mesma linha em outro commit."""
        return replace(self, head=head)

    def has(self, path: str) -> bool:
        """O arquivo é do alvo da linha (ou de uma dependência interna dele)?"""
        if not self.target.path:
            return in_root_target(path)
        owner = owner_of(path, self.targets)
        return owner is not None and owner.id in self.included

    def tag(self, version: Version) -> str:
        """Tag Git da versão na linha."""
        return release_tag(self.name.prefix, version)


@dataclass(frozen=True)
class Change:
    """Uma mudança na linha: o commit de squash (ou o PR que vai virar um)."""

    message: str
    base: str
    head: str
    where: str


def open_line(
    repo: GitRepo, branch: str, main: str, head: str, hotfix: bool
) -> tuple[Line | None, list[Problem]]:
    """Linha resolvida, ou por que a branch não é uma (LIN001)."""
    name = parse_line(branch)
    if name is None:
        return None, [Problem("LIN001", f"{branch!r} não segue release/<alvo>/X.Y", branch)]
    if not hotfix:
        message = f"{branch}: a linha entrega pelo fluxo de hotfix, que está desligado na main"
        return None, [Problem("LIN001", message, branch)]
    snap = take_snapshot(repo, head)
    target = next((t for t in snap.targets if _is(t, name)), None)
    if target is None:
        wanted = name.target or "na raiz do repositório"
        return None, [Problem("LIN001", f"{branch}: não existe target {wanted} na linha", branch)]
    included = closure(target.id, snap.graph)
    return Line(repo, name, main, snap.sha, target, snap.targets, included), []


def _is(target: Target, name: MaintenanceLine) -> bool:
    return target.id == name.target if name.target else not target.path


def engine_problem(main_ref: str) -> Problem | None:
    """LIN006: a linha roda com uma versão do engine diferente da que a main fixa."""
    if main_ref.split("-rc.", maxsplit=1)[0] == f"hermes/v{__version__}":
        return None
    message = f"a linha roda com o engine v{__version__}, mas a main fixa {main_ref}"
    return Problem("LIN006", message, "engine.ref")


def _governance(repo: GitRepo, rev: str) -> dict[str, str]:
    return {p: b for p, b in repo.tree_entries(rev, _GOVERNANCE_PATHS) if governs(p)}


def governance_problem(line: Line) -> Problem | None:
    """LIN006: hermes.yml, workflows, waivers e CODEOWNERS precisam ser iguais aos da main."""
    main, head = _governance(line.repo, line.main), _governance(line.repo, line.head)
    different = sorted(p for p in main.keys() | head.keys() if main.get(p) != head.get(p))
    if not different:
        return None
    message = f"a governança da linha difere da main: {', '.join(different)}"
    return Problem("LIN006", message, different[0])


def _blob(repo: GitRepo, rev: str, path: str) -> str | None:
    return dict(repo.tree_entries(rev, (path,))).get(path)


def _from_main(line: Line, head: str, path: str) -> bool:
    """O conteúdo do arquivo já esteve assim na main (atualização de governança)."""
    blob, main = _blob(line.repo, head, path), line.main
    if blob == _blob(line.repo, main, path):
        return True
    revisions = line.repo.file_history(main, path, _HISTORY)
    return any(_blob(line.repo, sha, path) == blob for sha in revisions)


def _upstream(line: Line, sha: str, change: Change) -> tuple[set[str], list[Problem]]:
    repo, short = line.repo, sha[:7]
    if not repo.is_ancestor(sha, line.main):
        return set(), [Problem("LIN004", f"o commit {short} não está na main", change.where)]
    if repo.is_ancestor(sha, change.base):
        return set(), [Problem("LIN004", f"o commit {short} já está na linha", change.where)]
    parents = repo.parents(sha)
    if len(parents) != 1:
        return set(), [Problem("LIN004", f"o commit {short} é um merge", change.where)]
    problems = []
    if not patch_only(repo.message(sha)):
        message = f"o commit {short} da main não é só correção (PATCH)"
        problems.append(Problem("LIN003", message, change.where))
    return set(repo.changed_files(parents[0], sha)), problems


def _file_problems(line: Line, change: Change, upstream: set[str]) -> list[Problem]:
    files = line.repo.changed_files(change.base, change.head)
    code = [f for f in files if not governs(f)]
    problems = [
        Problem("LIN005", f"{f} não é do target {line.target.id}", f)
        for f in code
        if not line.has(f)
    ]
    problems += [
        Problem("LIN005", f"{f} não foi alterado pelo commit da main", f)
        for f in code
        if line.has(f) and f not in upstream
    ]
    problems += [
        Problem("LIN006", f"{f} nunca esteve assim na main", f)
        for f in files
        if governs(f) and not _from_main(line, change.head, f)
    ]
    if not code:
        message = f"nenhum arquivo do target {line.target.id} muda"
        problems.append(Problem("LIN005", message, change.where))
    return problems


def change_problems(line: Line, change: Change) -> list[Problem]:
    """LIN003 a LIN006 de uma mudança (PR ou commit já mergeado)."""
    problems: list[Problem] = []
    units = [t.id for t in line.targets]
    if not patch_only(change.message) or not carries_fix(change.message, line.target.id, units):
        problems.append(Problem("LIN003", "a mudança não é uma correção (PATCH)", change.where))
    shas = upstream_shas(change.message)
    if not shas:
        message = "falta '(cherry picked from commit <sha>)' da correção na main"
        return [*problems, Problem("LIN004", message, change.where)]
    touched: set[str] = set()
    for sha in shas:
        files, found = _upstream(line, sha, change)
        touched |= files
        problems += found
    return problems + _file_problems(line, change, touched)


def adapted(line: Line, change: Change) -> bool:
    """O diff da mudança difere do dos commits da main (só informativo, LIN010)."""
    repo = line.repo
    files = repo.changed_files(change.base, change.head)
    paths = tuple(f for f in files if not governs(f))
    wanted: list[str] = []
    for sha in upstream_shas(change.message):
        if len(repo.parents(sha)) == 1:
            wanted += repo.changed_lines(repo.parents(sha)[0], sha, paths)
    fork = repo.merge_base(change.base, change.head)
    return tuple(sorted(wanted)) != repo.changed_lines(fork, change.head, paths)


def _commit_problems(line: Line, prs: PullRequests, sha: str) -> list[Problem]:
    where = f"commit {sha[:7]}"
    parents = line.repo.parents(sha)
    if len(parents) != 1:
        return [Problem("LIN002", f"{where} é um merge; a linha só recebe squash de PR", where)]
    change = Change(line.repo.message(sha), parents[0], sha, where)
    problems = change_problems(line, change)
    number = prs.pr_for_commit(sha)
    pr = prs.summary(number) if number is not None else None
    if pr is None or not pr.merged or pr.base_ref != line.name.branch:
        message = f"{where} não entrou por um PR para {line.name.branch}"
        problems.append(Problem("LIN002", message, where))
    return problems


def history_problems(line: Line, prs: PullRequests) -> list[Problem]:
    """LIN002 (nascimento e série) e as regras de cada commit que a linha tem a mais."""
    repo, name = line.repo, line.name
    try:
        fork = repo.merge_base(line.main, line.head)
    except GitError:
        return [Problem("LIN002", f"{name.branch} não tem histórico em comum com a main")]
    series = f"{name.prefix}v{name.major}.{name.minor}"
    if latest_in_series(repo.tags_at(fork), name) is None:
        return [Problem("LIN002", f"{name.branch} não nasceu do commit de uma tag {series}.Z")]
    latest = latest_in_series(repo.tags(), name)
    if latest is not None and not repo.is_ancestor(line.tag(latest), line.head):
        message = f"a tag {line.tag(latest)} não está na linha: a série avançou fora dela"
        return [Problem("LIN002", message)]
    commits = repo.commits(line.main, line.head)
    return [p for sha in commits for p in _commit_problems(line, prs, sha)]


def protection_problems(prs: PullRequests, branch: str, default: str) -> list[Problem]:
    """LIN007: a linha precisa estar, no mínimo, tão protegida quanto a main."""
    gaps = protection_gaps(prs.branch_rules(branch), prs.branch_rules(default))
    if not gaps:
        return []
    return [Problem("LIN007", f"{branch} sem a proteção da main: {'; '.join(gaps)}", branch)]


def line_next(line: Line, preview: bool = False) -> Version | None:
    """Próximo PATCH da última tag da MESMA série; ``None`` se não há correção a liberar.
    ``preview`` (PR) conta a correção que ainda não entrou."""
    last = latest_in_series(line.repo.tags(), line.name)
    if last is None:
        return None
    if not preview and not line.repo.commits(line.tag(last), line.head):
        return None
    return last.bump("patch")


def line_version(line: Line, preview: bool = False) -> VersionInfo | None:
    """``line_next`` no formato do relatório."""
    new = line_next(line, preview)
    if new is None:
        return None
    return VersionInfo(
        target=line.target.id,
        version=str(new),
        previous=str(Version(new.major, new.minor, new.patch - 1)),
        level="patch",
    )


def line_upstreams(line: Line) -> tuple[str, ...]:
    """Commits da main que a linha trouxe, na ordem."""
    repo = line.repo
    commits = repo.commits(line.main, line.head)
    found = [u for sha in commits for u in upstream_shas(repo.message(sha))]
    return tuple(dict.fromkeys(found))
