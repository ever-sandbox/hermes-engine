"""Quem escreveu o código que uma entrega leva à produção, pelo histórico do git (ADR 0030)."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from hermes.adapters.git import GitRepo, GitTree
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import dump_yaml
from hermes.domain.four_eyes import EyesMode, PrPeople
from hermes.domain.overlay_images import ImageRef
from hermes.domain.promotion import Origin, origin_path, overlay_path, with_image_digest
from hermes.domain.release import Acceptance, Candidate, acceptance_path, candidate_path
from hermes.domain.release import manifest_hash as sha_of
from hermes.services.four_eyes import CodeHistory, Delivered, delivered_digests
from hermes.services.release_policy import ReleaseCheck, release_findings
from tests.integration.test_cli import commit, git, write
from tests.unit.pr_fakes import PeopleFakes
from tests.unit.test_promotion import CONFIG

D1, D2 = ("sha256:" + c * 64 for c in "12")
IMAGE = "ghcr.io/acme/api"


class Repo:
    def __init__(self, root: Path) -> None:
        self.root = root
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "user.email", "dev@example.com")
        git(root, "config", "user.name", "dev")
        write(
            root,
            "apps/loja/api/Api.csproj",
            '<Project><ProjectReference Include="../../../libs/core/Core.csproj"/></Project>',
        )
        write(root, "apps/loja/web/angular.json", "{}")
        write(root, "libs/core/Core.csproj", "<Project/>")
        self.first = commit(root, "chore: base")

    def change(self, path: str) -> str:
        write(self.root, path, self.root.name + path)
        return commit(self.root, f"feat: {path}")

    def env(self, env: str, digest: str, sha: str | None) -> None:
        overlay = with_image_digest(None, IMAGE, digest)
        write(self.root, overlay_path("api", env), dump_yaml(overlay))
        if sha is not None:
            origin = Origin("api", IMAGE, digest, sha)
            write(self.root, origin_path("api", env), dump_yaml(origin.to_doc()))
        commit(self.root, f"hermes: promover {env}")

    def history(self, base: str = "main") -> CodeHistory:
        repo = GitRepo(self.root)
        return CodeHistory(repo, repo.resolve(base), Worktree(self.root))

    def commits(self, digest: str, base: str = "main") -> set[str]:
        return self.history(base)._commits(Delivered("api", "prod", digest))


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path)


def test_range_goes_from_production_to_the_new_digest(repo: Repo) -> None:
    repo.env("prod", D1, repo.first)
    code = repo.change("apps/loja/api/X.cs")
    lib = repo.change("libs/core/Y.cs")
    shared = repo.change("Directory.Build.props")
    for other in ("apps/loja/web/z.ts", "docs/a.md", "apps/loja/api/docs/a.md", "infra/x.yaml"):
        repo.change(other)
    end = GitRepo(repo.root).resolve("HEAD")
    repo.env("dev", D2, end)
    later = repo.change("apps/loja/api/Depois.cs")
    assert repo.commits(D2) == {code, lib, shared}
    assert later not in repo.commits(D2)
    assert repo.commits(D1) == set()  # rollback: nada novo


def test_lying_in_the_pr_does_not_hide_the_known_commits(repo: Repo) -> None:
    repo.env("prod", D1, repo.first)
    code = repo.change("apps/loja/api/X.cs")
    repo.env("dev", D2, code)
    base = GitRepo(repo.root).resolve("HEAD")
    for forged in (repo.first, "--upload-pack=x", "f" * 40):
        repo.env("prod", D2, forged)
        assert code in repo.commits(D2, base), forged


def test_origin_of_the_pr_also_counts_when_the_base_knows_less(repo: Repo) -> None:
    """Origem antiga na base não encolhe a lista: vale a união com a do PR."""
    repo.env("prod", D1, repo.first)
    old = repo.change("apps/loja/api/X.cs")
    repo.env("dev", D2, old)
    newer = repo.change("apps/loja/api/Y.cs")
    base = GitRepo(repo.root).resolve("HEAD")
    repo.env("prod", D2, newer)
    assert repo.commits(D2, base) == {old, newer}


def test_origin_of_the_pr_is_only_a_full_commit(repo: Repo) -> None:
    history = repo.history()
    assert history._resolve(repo.first) == repo.first
    for other in ("HEAD", "main", repo.first[:7], "--all"):
        assert history._resolve(other) is None


def test_unknown_origin_counts_everything_since_production(repo: Repo) -> None:
    repo.env("prod", D1, repo.first)
    code = repo.change("apps/loja/api/X.cs")
    assert repo.commits(D2) == {code}


def test_first_production_counts_the_whole_history(repo: Repo) -> None:
    code = repo.change("apps/loja/api/X.cs")
    repo.env("dev", D2, code)
    assert repo.commits(D2) == {repo.first, code}


def test_delivered_digests_are_the_new_ones_of_the_environment(repo: Repo) -> None:
    repo.env("prod", D1, repo.first)
    base = GitTree(GitRepo(repo.root), GitRepo(repo.root).resolve("HEAD"))
    path = overlay_path("api", "prod")
    tree = Worktree(repo.root)
    assert delivered_digests(base, tree, [path], {"prod"}) == []
    write(repo.root, path, dump_yaml(with_image_digest(None, IMAGE, D2)))
    assert delivered_digests(base, tree, [path], {"prod"}) == [Delivered("api", "prod", D2)]
    assert delivered_digests(base, tree, [path], {"dev"}) == []
    assert delivered_digests(base, tree, ["x"], {"prod"}) == []


# --------------------------------------------------------------- aceite da candidata


class PRs(PeopleFakes):
    """Ana aprovou a candidata (PR 8); os autores vêm do commit."""

    def __init__(self, authors: Mapping[str, frozenset[str]], people: PrPeople) -> None:
        self.authors, self.people = authors, people

    def author_and_reviews(self, number: int) -> tuple[str, list[tuple[str, str]]]:
        return "hermes-pat", [("ana", "APPROVED")]

    def merged_files(self, number: int) -> tuple[str, ...]:
        return (candidate_path(1),)

    def is_team_member(self, *_: str) -> bool:
        return False


def _check(repo: Repo, changed: Sequence[str], base: str, mode: EyesMode) -> ReleaseCheck:
    git_repo = GitRepo(repo.root)
    sha = git_repo.resolve(base)
    tree = Worktree(repo.root)

    def read(path: str) -> str | None:
        return git_repo.read_file(sha, path)

    return ReleaseCheck(
        config=CONFIG,
        pr_number=8,
        changed=changed,
        base_files=frozenset(git_repo.list_files(sha)),
        head_files=frozenset(tree.list_files()),
        read_base=read,
        read_head=tree.read,
        history=CodeHistory(git_repo, sha, tree, mode),
    )


def _candidate(repo: Repo) -> tuple[str, str]:
    """Candidata 1 (D2) em preparo: (commit do código, texto do manifesto)."""
    repo.env("prod", D1, repo.first)
    code = repo.change("apps/loja/api/X.cs")
    repo.env("homolog", D2, code)
    text = dump_yaml(
        Candidate(1, "homolog", "prod", "c" * 40, {"api": ImageRef(IMAGE, D2)}).to_doc()
    )
    return code, text


def _ids(prs: Any, check: ReleaseCheck) -> list[str]:
    return [f.rule_id for f in release_findings(prs, check)]


def test_author_of_the_code_does_not_accept_the_candidate(repo: Repo) -> None:
    code, text = _candidate(repo)
    base = GitRepo(repo.root).resolve("HEAD")
    write(repo.root, candidate_path(1), text)
    changed = [candidate_path(1)]

    def strict() -> ReleaseCheck:
        return _check(repo, changed, base, EyesMode.ESTRITO)

    wrote = PRs({code: frozenset({"ana"})}, PrPeople())
    (found,) = release_findings(wrote, strict())  # type: ignore[arg-type]
    assert (found.rule_id, "ana (escreveu" in found.message) == ("ACE001", True)
    assert _ids(PRs({code: frozenset({"bia"})}, PrPeople()), strict()) == []
    asked = PRs({}, PrPeople(requesters=frozenset({"ana"})))
    assert _ids(asked, strict()) == ["ACE001"]
    assert _ids(wrote, _check(repo, changed, base, EyesMode.SEM_AUTORIA)) == []


def test_acceptance_is_rechecked_when_it_enters_and_kept_afterwards(repo: Repo) -> None:
    code, text = _candidate(repo)
    write(repo.root, candidate_path(1), text)
    base = commit(repo.root, "hermes: candidata 1")
    record = Acceptance(1, sha_of(text), 8, ("ana",))
    write(repo.root, acceptance_path(1), dump_yaml(record.to_doc()))
    overlay = overlay_path("api", "prod")
    write(repo.root, overlay, dump_yaml(with_image_digest(None, IMAGE, D2)))
    changed = [overlay, acceptance_path(1)]
    wrote = PRs({code: frozenset({"ana"})}, PrPeople())
    assert _ids(wrote, _check(repo, changed, base, EyesMode.ESTRITO)) == ["REL002"]
    merged = commit(repo.root, "hermes: promover prod")
    write(repo.root, overlay, dump_yaml(with_image_digest(None, IMAGE, D2)) + "# volta\n")
    # Rollback: o aceite já entrou; o intervalo de hoje não é o daquela candidata.
    assert _ids(wrote, _check(repo, [overlay], merged, EyesMode.ESTRITO)) == []
    gone = PRs({}, PrPeople())
    gone.participants = None  # type: ignore[method-assign,assignment]  # a atividade pode ter sumido
    assert _ids(gone, _check(repo, [overlay], merged, EyesMode.ESTRITO)) == []
