"""Operações de PR no GitHub usadas pela promoção e pela aprovação de produção."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.adapters.github_commits import Files, commit_files, content_of
from hermes.adapters.github_people import commit_people, pr_people
from hermes.domain.four_eyes import PrPeople, request_message, requesters_in
from hermes.domain.hermes_branches import in_family
from hermes.domain.org_reading import OrgReading

__all__ = ["HERMES_BRANCH_PREFIX", "BranchPr", "PrSummary", "PullRequests"]

HERMES_BRANCH_PREFIX = "hermes/"
"""Branches que o Hermes cria e pode apagar sozinho."""

_AUTO_MERGE = """
mutation($id: ID!) {
  enablePullRequestAutoMerge(input: {pullRequestId: $id, mergeMethod: SQUASH}) {
    pullRequest { number }
  }
}
"""


@dataclass(frozen=True)
class PrSummary:
    """O que o Hermes precisa saber de um PR: título, autor, branch e o merge."""

    number: int
    title: str
    author: str
    head_ref: str
    merged: bool
    merged_at: str | None = None
    base_ref: str = ""


@dataclass(frozen=True)
class BranchPr:
    """O PR de uma branch: ``state`` é ``open``, ``merged`` ou ``closed``."""

    number: int
    node_id: str
    url: str
    state: str


def _branch_pr(pr: Mapping[str, Any]) -> BranchPr:
    state = "merged" if pr.get("merged_at") else str(pr.get("state", ""))
    return BranchPr(
        int(pr["number"]), str(pr.get("node_id", "")), str(pr.get("html_url", "")), state
    )


@dataclass(frozen=True)
class PullRequests:
    """PRs de um repositório (``owner/nome``)."""

    gh: GitHubClient
    repo: str
    reader: GitHubClient | None = None
    """Lê membros de time (o ``GITHUB_TOKEN`` não lê); sem ele, usa ``gh`` (ADR 0027)."""
    reading: OrgReading | None = None
    """Times já lidos por um passo anterior; vale no lugar de ``reader``."""
    requested_by: tuple[str, ...] = ()
    """Quem disparou à mão: vai no rodapé dos commits que o Hermes grava (ADR 0030)."""

    def open_branch_with_files(
        self, branch: str, from_sha: str, files: Files, message: str
    ) -> None:
        """Cria a branch já com ``from_sha`` + um commit com todos os arquivos.

        Conteúdo ``None`` remove o arquivo (se ele existir).
        """
        commit = commit_files(self.gh, self.repo, from_sha, files, self._signed(message))
        ref = {"ref": f"refs/heads/{branch}", "sha": commit}
        self.gh.call("POST", f"/repos/{self.repo}/git/refs", ref)

    def complete_branch(self, branch: str, from_sha: str, files: Files, message: str) -> None:
        """Termina uma branch que já existe: um commit só com o que falta ou difere (nenhum, se
        nada difere: commit novo derrubaria aprovações).

        Branch com arquivo a mais (ou fora de ``from_sha``) é refeita do zero; branch ainda sem
        commit recebe todos os arquivos, como se fosse nova.
        """
        path = f"/repos/{self.repo}/compare/{from_sha}...{quote(branch, safe='')}"
        found = self.gh.get(path) or {}
        changed = {str(f["filename"]) for f in found.get("files") or []}
        if found.get("status") != "ahead" or not changed <= set(files):
            self.rewrite_branch(branch, from_sha, files, message)
            return
        ref = self.gh.call("GET", f"/repos/{self.repo}/git/ref/heads/{branch}")
        head = str(ref["object"]["sha"])
        signed = self._signed(message)
        commit = commit_files(self.gh, self.repo, head, files, signed, only_changed=True)
        if commit is not None:
            self._point(branch, commit, force=False)

    def rewrite_branch(self, branch: str, onto_sha: str, files: Files, message: str) -> None:
        """Troca a branch (do Hermes) por ``onto_sha`` + um commit com os arquivos, numa escrita
        só da ref: uma queda no meio deixa a branch como estava, nunca vazia."""
        commit = commit_files(self.gh, self.repo, onto_sha, files, self._signed(message))
        self._point(branch, str(commit), force=True)

    def _point(self, branch: str, sha: str, force: bool) -> None:
        ref = f"/repos/{self.repo}/git/refs/heads/{branch}"
        self.gh.call("PATCH", ref, {"sha": sha, "force": force})

    def open_prs_with_prefix(self, prefix: str) -> list[tuple[int, str]]:
        """(número, branch) dos PRs abertos da família ``prefix`` (``<prefixo><sha7>``).

        PR de fork fica de fora: a branch dele pode ter qualquer nome.
        """
        pulls = self.gh.get_all(f"/repos/{self.repo}/pulls?state=open") or []
        heads = [(int(p["number"]), str(p["head"]["ref"])) for p in pulls if self._own(p)]
        return [(number, branch) for number, branch in heads if in_family(branch, prefix)]

    def changed_paths(self, number: int) -> tuple[str, ...]:
        """Caminhos que o PR altera (sem ler o conteúdo)."""
        changed = self.gh.get_all(f"/repos/{self.repo}/pulls/{number}/files") or []
        return tuple(str(item["filename"]) for item in changed)

    def files_at(self, number: int, branch: str) -> dict[str, str | None]:
        """Arquivos que o PR altera, com o conteúdo na branch (``None`` = removido)."""
        changed = self.gh.get_all(f"/repos/{self.repo}/pulls/{number}/files") or []
        result: dict[str, str | None] = {}
        for item in changed:
            path = str(item["filename"])
            if item.get("status") == "removed":
                result[path] = None
                continue
            found = self.gh.get(f"/repos/{self.repo}/contents/{path}?ref={branch}")
            result[path] = content_of(found) or ""
        return result

    def _signed(self, message: str) -> str:
        """Mensagem com o rodapé de quem disparou, sem repetir quem ela já cita."""
        cited = requesters_in(message)
        return request_message(message, [n for n in self.requested_by if n not in cited])

    def requesters(self, number: int) -> frozenset[str]:
        """Quem pediu o PR à mão, pelos rodapés dos commits da branch dele."""
        commits = self.gh.get_all(f"/repos/{self.repo}/pulls/{number}/commits") or []
        texts = (str((c.get("commit") or {}).get("message", "")) for c in commits)
        return frozenset(name for text in texts for name in requesters_in(text))

    def create(self, branch: str, base: str, title: str, body: str) -> tuple[int, str, str]:
        """Abre o PR; retorna (número, node_id, url)."""
        pr = self.gh.call(
            "POST",
            f"/repos/{self.repo}/pulls",
            {"head": branch, "base": base, "title": title, "body": body},
        )
        return int(pr["number"]), str(pr["node_id"]), str(pr["html_url"])

    def update(self, number: int, title: str, body: str) -> str:
        """Troca título e corpo de um PR aberto; retorna a URL."""
        pr = self.gh.call(
            "PATCH", f"/repos/{self.repo}/pulls/{number}", {"title": title, "body": body}
        )
        return str(pr["html_url"])

    def request_reviews(self, number: int, users: Sequence[str], teams: Sequence[str]) -> str:
        """Pede revisão (notifica pelo GitHub); o autor do PR é tirado. Falha vira aviso."""
        pr = self.gh.get(f"/repos/{self.repo}/pulls/{number}") or {}
        author = str(pr.get("user", {}).get("login", "")).lower()
        people = [u for u in users if u.lower() != author]
        if not people and not teams:
            return f"PR #{number}: nenhum revisor a pedir (só o autor estava na lista)"
        body = {"reviewers": people, "team_reviewers": list(teams)}
        try:
            self.gh.call("POST", f"/repos/{self.repo}/pulls/{number}/requested_reviewers", body)
        except GitHubError as exc:
            return f"PR #{number}: não deu para pedir revisão ({exc}); avise os aprovadores"
        who = ", ".join([*(f"@{u}" for u in people), *(f"time {t}" for t in teams)])
        return f"PR #{number}: revisão pedida a {who}"

    def file_exists(self, branch: str, path: str) -> bool:
        """Se o arquivo existe na branch agora (pela API, não pelo checkout)."""
        return self.gh.get(f"/repos/{self.repo}/contents/{path}?ref={branch}") is not None

    def pr_for_branch(self, branch: str) -> BranchPr | None:
        """PR desta branch (do próprio repositório): o aberto, senão o mergeado, senão o fechado."""
        head = f"{self.repo.split('/', 1)[0]}:{quote(branch, safe='')}"
        pulls = self.gh.get_all(f"/repos/{self.repo}/pulls?state=all&head={head}") or []
        found = [_branch_pr(p) for p in pulls if str(p["head"]["ref"]) == branch and self._own(p)]
        order = ("open", "merged", "closed")
        return min(found, key=lambda p: order.index(p.state), default=None)

    def branches_with_prefix(self, prefix: str) -> set[str]:
        """Branches com o prefixo: as que existem e as dos PRs recentes (mesmo já apagadas)."""
        refs = self.gh.get_all(f"/repos/{self.repo}/git/matching-refs/heads/{prefix}") or []
        pulls = (
            self.gh.get(
                f"/repos/{self.repo}/pulls?state=all&sort=created&direction=desc&per_page=100"
            )
            or []
        )
        names = {str(r["ref"]).removeprefix("refs/heads/") for r in refs}
        names |= {str(p["head"]["ref"]) for p in pulls if self._own(p)}
        return {n for n in names if n.startswith(prefix)}

    def _own(self, pr: Mapping[str, Any]) -> bool:
        """PR cuja branch é deste repositório (fork, ou fork apagado, nunca é do Hermes)."""
        repo = (pr.get("head") or {}).get("repo") or {}
        return str(repo.get("full_name", "")).lower() == self.repo.lower()

    def branch_exists(self, branch: str) -> bool:
        """Se a branch existe no repositório (aberta, fechada ou já mergeada sem apagar)."""
        return self.gh.get(f"/repos/{self.repo}/git/ref/heads/{branch}") is not None

    def close_open_with_prefix(
        self, prefix: str, keep: int, comment: str, label: str | None = None
    ) -> list[int]:
        """Fecha os PRs abertos da família ``prefix`` (exceto ``keep``), com a etiqueta, e apaga
        a branch quando ela é do Hermes."""
        closed: list[int] = []
        for number, branch in self.open_prs_with_prefix(prefix):
            if number == keep:
                continue
            issue = f"/repos/{self.repo}/issues/{number}"
            self.gh.call("POST", f"{issue}/comments", {"body": comment})
            if label:
                self.gh.call("POST", f"{issue}/labels", {"labels": [label]})
            self.gh.call("PATCH", f"/repos/{self.repo}/pulls/{number}", {"state": "closed"})
            self._delete_hermes_branch(branch)
            closed.append(number)
        return closed

    def delete_closed_branches(self, prefix: str) -> list[str]:
        """Apaga as branches da família ``prefix`` que sobraram de PRs do Hermes já fechados ou
        mergeados (fechados por versão sem a limpeza, à mão, ou com o repo sem
        ``delete_branch_on_merge``); retorna as apagadas.

        Branch de PR aberto nunca é apagada; branch sem PR também fica (pode ser de uma execução
        que ainda vai abri-lo).
        """
        if not prefix.startswith(HERMES_BRANCH_PREFIX):
            return []
        refs = self.gh.get_all(f"/repos/{self.repo}/git/matching-refs/heads/{prefix}") or []
        names = sorted({str(r["ref"]).removeprefix("refs/heads/") for r in refs})
        gone: list[str] = []
        for branch in (n for n in names if in_family(n, prefix)):
            found = self.pr_for_branch(branch)
            if found is not None and found.state != "open" and self._delete_hermes_branch(branch):
                gone.append(branch)
        return gone

    def _delete_hermes_branch(self, branch: str) -> bool:
        """Apaga a branch do PR fechado, só se for do Hermes (GOV-BR-004: sem branch morta).

        Falha (branch já apagada, sem permissão) não interrompe a entrega: retorna ``False``.
        """
        if not branch.startswith(HERMES_BRANCH_PREFIX):
            return False
        try:
            self.gh.call("DELETE", f"/repos/{self.repo}/git/refs/heads/{branch}")
        except GitHubError:
            return False
        return True

    def upsert_comment(self, number: int, marker: str, body: str) -> None:
        """Cria ou atualiza o comentário do PR que contém ``marker`` (um só por PR)."""
        path = f"/repos/{self.repo}/issues/{number}/comments"
        for comment in self.gh.get_all(path) or []:
            if marker in str(comment.get("body", "")):
                url = f"/repos/{self.repo}/issues/comments/{comment['id']}"
                self.gh.call("PATCH", url, {"body": body})
                return
        self.gh.call("POST", path, {"body": body})

    def enable_auto_merge(self, node_id: str) -> None:
        """Liga o auto-merge (squash): o PR entra quando o ``Hermes CI`` passar.

        O GraphQL responde HTTP 200 mesmo quando recusa (ex.: auto-merge desligado no repo);
        a recusa vem em ``errors`` e vira ``GitHubError`` com a mensagem do GitHub.
        """
        body = {"query": _AUTO_MERGE, "variables": {"id": node_id}}
        answer = self.gh.call("POST", "/graphql", body)
        errors = answer.get("errors") if isinstance(answer, dict) else None
        if errors:
            detail = "; ".join(str(e.get("message", e)) for e in errors if isinstance(e, dict))
            msg = f"GitHub recusou o auto-merge: {detail or errors}"
            raise GitHubError(msg)

    def author_and_reviews(self, number: int) -> tuple[str, list[tuple[str, str]]]:
        """Autor do PR e revisões (usuário, estado) em ordem cronológica.

        Aprovação de um commit que não é mais o head vira ``STALE``: não conta (ADR 0030)."""
        pr = self.gh.get(f"/repos/{self.repo}/pulls/{number}") or {}
        reviews = self.gh.get_all(f"/repos/{self.repo}/pulls/{number}/reviews") or []
        author = str(pr.get("user", {}).get("login", ""))
        head = str((pr.get("head") or {}).get("sha", ""))
        # Conta apagada: a API devolve user nulo; a revisão não é de ninguém.
        kept = [r for r in reviews if r.get("user")]
        return author, [(str(r["user"]["login"]), _review_state(r, head)) for r in kept]

    def participants(self, number: int) -> PrPeople:
        """Quem participou do PR (pushes, commits e pedido)."""
        return pr_people(self.gh, self.repo, number)

    def commit_people(self, shas: Sequence[str]) -> dict[str, frozenset[str]]:
        """Commit -> quem o escreveu."""
        return commit_people(self.gh, self.repo, shas)

    def pr_for_commit(self, sha: str) -> int | None:
        """PR cujo merge gerou o commit (squash), se houver."""
        for pr in self.gh.get_all(f"/repos/{self.repo}/commits/{sha}/pulls") or []:
            if pr.get("merge_commit_sha") == sha:
                return int(pr["number"])
        return None

    def summary(self, number: int) -> PrSummary | None:
        """Título, autor, branch e merge do PR; ``None`` se ele não existe."""
        pr = self.gh.get(f"/repos/{self.repo}/pulls/{number}")
        if not isinstance(pr, dict):
            return None
        return PrSummary(
            number=int(pr["number"]),
            title=str(pr.get("title", "")),
            author=str((pr.get("user") or {}).get("login", "")),
            head_ref=str((pr.get("head") or {}).get("ref", "")),
            merged=bool(pr.get("merged")),
            merged_at=pr.get("merged_at"),
            base_ref=str((pr.get("base") or {}).get("ref", "")),
        )

    def check_state(self, sha: str, context: str) -> str | None:
        """Estado do commit status ``context`` no commit, ou ``None`` se não há."""
        found = self._status(sha, context)
        return str(found.get("state")) if found is not None else None

    def check_description(self, sha: str, context: str) -> str | None:
        """Descrição do commit status ``context``, se ele é sucesso."""
        found = self._status(sha, context)
        ok = found is not None and found.get("state") == "success"
        return str(found.get("description") or "") if found is not None and ok else None

    def _status(self, sha: str, context: str) -> dict[str, Any] | None:
        found = self.gh.get(f"/repos/{self.repo}/commits/{sha}/status?per_page=100") or {}
        return next((s for s in found.get("statuses") or [] if s.get("context") == context), None)

    def branch_rules(self, branch: str) -> list[dict[str, Any]]:
        """Regras ativas (rulesets) da branch, pela API."""
        return self.gh.get_all(f"/repos/{self.repo}/rules/branches/{quote(branch)}") or []

    def merged_files(self, number: int) -> tuple[str, ...] | None:
        """Arquivos de um PR mergeado; ``None`` se o PR não existe ou não foi mergeado."""
        pr = self.gh.get(f"/repos/{self.repo}/pulls/{number}") or {}
        if not pr.get("merged"):
            return None
        files = self.gh.get_all(f"/repos/{self.repo}/pulls/{number}/files") or []
        return tuple(str(f["filename"]) for f in files)

    def is_team_member(self, org: str, team: str, user: str) -> bool:
        """Se o usuário é membro ativo do time."""
        if self.reading is not None:
            return self.reading.is_member(org, team, user)
        found = (self.reader or self.gh).get(f"/orgs/{org}/teams/{team}/memberships/{user}")
        return isinstance(found, dict) and found.get("state") == "active"

    @property
    def reads_teams(self) -> bool:
        """Há como reconhecer os membros de um time?"""
        return self.reader is not None or self.reading is not None

    def current_labelers(self, number: int, label: str) -> list[str]:
        """Quem colocou a etiqueta, se ela ainda está no PR (remoção posterior anula)."""
        events = self.gh.get_all(f"/repos/{self.repo}/issues/{number}/events") or []
        actors: list[str] = []
        for event in events:
            if (event.get("label") or {}).get("name") != label:
                continue
            actor = str((event.get("actor") or {}).get("login", ""))
            if event.get("event") == "labeled":
                actors.append(actor)
            elif event.get("event") == "unlabeled":
                actors.clear()
        return actors


def _review_state(review: Mapping[str, Any], head: str) -> str:
    state = str(review["state"])
    current = bool(head) and review.get("commit_id") == head
    return state if state != "APPROVED" or current else "STALE"
