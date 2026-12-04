"""Operações de PR no GitHub usadas pela promoção e pela aprovação de produção."""

import base64
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.adapters.github_people import commit_people, pr_people
from hermes.domain.four_eyes import PrPeople, request_message, requesters_in
from hermes.domain.hermes_branches import in_family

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
    requested_by: tuple[str, ...] = ()
    """Quem disparou à mão: vai no rodapé dos commits que o Hermes grava (ADR 0030)."""

    def open_branch_with_files(
        self, branch: str, from_sha: str, files: Mapping[str, str | None], message: str
    ) -> None:
        """Cria a branch a partir de ``from_sha`` e grava os arquivos (um commit por arquivo).

        Conteúdo ``None`` remove o arquivo (se ele existir).
        """
        self.gh.call(
            "POST", f"/repos/{self.repo}/git/refs", {"ref": f"refs/heads/{branch}", "sha": from_sha}
        )
        self._write_files(branch, files, message)

    def complete_branch(
        self, branch: str, from_sha: str, files: Mapping[str, str | None], message: str
    ) -> None:
        """Termina uma branch que já existe: grava só o que falta ou difere.

        Branch com arquivo a mais (ou fora de ``from_sha``) é refeita do zero; branch ainda sem
        commit recebe todos os arquivos, como se fosse nova.
        """
        path = f"/repos/{self.repo}/compare/{from_sha}...{quote(branch, safe='')}"
        found = self.gh.get(path) or {}
        changed = {str(f["filename"]) for f in found.get("files") or []}
        if found.get("status") == "identical":
            self._write_files(branch, files, message)
        elif found.get("status") == "ahead" and changed <= set(files):
            self._write_files(branch, files, message, only_changed=True)
        else:
            self.rebase_branch_with_files(branch, from_sha, files, message)

    def rebase_branch_with_files(
        self, branch: str, onto_sha: str, files: Mapping[str, str | None], message: str
    ) -> None:
        """Aponta a branch (do Hermes) para ``onto_sha`` e regrava os arquivos: o PR fica sem
        conflito com a base e com o mesmo conteúdo."""
        self.gh.call(
            "PATCH",
            f"/repos/{self.repo}/git/refs/heads/{branch}",
            {"sha": onto_sha, "force": True},
        )
        self._write_files(branch, files, message)

    def rewrite_branch(
        self, branch: str, onto_sha: str, files: Mapping[str, str | None], message: str
    ) -> None:
        """Troca a branch (do Hermes) por ``onto_sha`` + um commit com os arquivos, numa escrita
        só da ref: uma queda no meio deixa a branch como estava, nunca vazia."""
        repo = f"/repos/{self.repo}"
        entries: list[dict[str, Any]] = []
        for path, content in files.items():
            entry: dict[str, Any] = {"path": path, "mode": "100644", "type": "blob"}
            if content is not None:
                entries.append({**entry, "content": content})
            elif self.file_exists(onto_sha, path):
                entries.append({**entry, "sha": None})
        base = self.gh.get(f"{repo}/git/commits/{onto_sha}")
        if not isinstance(base, dict):
            msg = f"commit {onto_sha[:7]} não encontrado em {self.repo}"
            raise GitHubError(msg)
        tree = self.gh.call(
            "POST", f"{repo}/git/trees", {"base_tree": base["tree"]["sha"], "tree": entries}
        )
        body = {"message": self._signed(message), "tree": tree["sha"], "parents": [onto_sha]}
        commit = self.gh.call("POST", f"{repo}/git/commits", body)
        ref = f"{repo}/git/refs/heads/{branch}"
        self.gh.call("PATCH", ref, {"sha": commit["sha"], "force": True})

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
            result[path] = _content(found) or ""
        return result

    def _write_files(
        self,
        branch: str,
        files: Mapping[str, str | None],
        message: str,
        only_changed: bool = False,
    ) -> None:
        message = self._signed(message)
        for path, content in files.items():
            current = self.gh.get(f"/repos/{self.repo}/contents/{path}?ref={branch}")
            if only_changed and content is not None and _content(current) == content:
                continue
            sha = str(current["sha"]) if isinstance(current, dict) and "sha" in current else None
            body: dict[str, str] = {"message": message, "branch": branch}
            if sha is not None:
                body["sha"] = sha
            if content is None:
                if sha is not None:
                    self.gh.call("DELETE", f"/repos/{self.repo}/contents/{path}", body)
                continue
            body["content"] = base64.b64encode(content.encode()).decode()
            self.gh.call("PUT", f"/repos/{self.repo}/contents/{path}", body)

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

    def _delete_hermes_branch(self, branch: str) -> None:
        """Apaga a branch do PR fechado, só se for do Hermes (GOV-BR-004: sem branch morta).

        Falha (branch já apagada, sem permissão) não interrompe a entrega.
        """
        if not branch.startswith(HERMES_BRANCH_PREFIX):
            return
        try:
            self.gh.call("DELETE", f"/repos/{self.repo}/git/refs/heads/{branch}")
        except GitHubError:
            return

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
        found = self.gh.get(f"/repos/{self.repo}/commits/{sha}/status?per_page=100") or {}
        states = (s for s in found.get("statuses") or [] if s.get("context") == context)
        return next((str(s.get("state")) for s in states), None)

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
        found = (self.reader or self.gh).get(f"/orgs/{org}/teams/{team}/memberships/{user}")
        return isinstance(found, dict) and found.get("state") == "active"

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


def _content(found: Any) -> str | None:
    """Texto de um arquivo devolvido pela API de conteúdo."""
    if not isinstance(found, dict) or "content" not in found:
        return None
    return base64.b64decode(found["content"]).decode(errors="replace")
