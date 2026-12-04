"""Quatro olhos (ADR 0030): quem participou da mudança não é quem a aprova em produção."""

import argparse
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.adapters.github_prs import PullRequests
from hermes.contracts.org_config import HermesOrgConfig
from hermes.domain.four_eyes import EyesMode, PrPeople, judge, request_message, requesters_in
from hermes.domain.promotion import overlay_path
from hermes.domain.quarantine import NO_QUARANTINE
from hermes.domain.rollback import rollback_branch
from hermes.entrypoints import delivery_commands
from hermes.services.approvals import ProductionChange, approval_state, production_findings
from hermes.services.four_eyes import Eyes
from tests.unit.fake_hub import REPO, FakeHub
from tests.unit.pr_fakes import PeopleFakes
from tests.unit.test_promotion import CONFIG

ANA, BIA = frozenset({"Ana"}), frozenset({"bia"})
NOBODY = PrPeople()
C1, C2 = "1" * 40, "2" * 40

# --------------------------------------------------------------------------- domínio


@pytest.mark.parametrize(
    "people", [PrPeople(pushers=ANA), PrPeople(committers=ANA), PrPeople(requesters=ANA)]
)
def test_who_took_part_in_the_pr_does_not_count(people: PrPeople) -> None:
    for mode in EyesMode:
        state = judge(["ana", "bia"], people, {}, mode)
        off = mode is EyesMode.DESLIGADO
        assert state.valid == (("ana", "bia") if off else ("bia",)), mode


def test_who_wrote_the_code_does_not_count() -> None:
    code = {C1: ANA}
    strict = judge(["ana"], NOBODY, code, EyesMode.ESTRITO)
    assert (strict.valid, strict.refused) == ((), {"ana": "escreveu 1111111"})
    assert "ana (escreveu 1111111)" in strict.note
    assert judge(["ana", "bia"], NOBODY, code, EyesMode.ESTRITO).valid == ("bia",)
    assert judge(["ana"], NOBODY, code, EyesMode.SEM_AUTORIA).valid == ("ana",)


def test_small_squad_reviews_each_other_when_crossed() -> None:
    code = {C1: ANA, C2: BIA}
    assert judge(["ana", "bia"], NOBODY, code, EyesMode.ESTRITO).valid == ()
    assert judge(["ana", "bia"], NOBODY, code, EyesMode.CRUZADO).valid == ("ana", "bia")
    assert judge(["ana"], NOBODY, code, EyesMode.CRUZADO).valid == ()
    together = {C1: ANA | BIA}  # escreveram juntas: ninguém mais viu
    assert judge(["ana", "bia"], NOBODY, together, EyesMode.CRUZADO).valid == ()
    asked = PrPeople(requesters=BIA)
    assert judge(["ana", "bia"], asked, code, EyesMode.CRUZADO).valid == ()


def test_request_goes_in_the_commit_and_comes_back() -> None:
    message = request_message("chore: x", ("ana", "ana", ""))
    assert message == "chore: x\n\nPedido-por: ana"
    assert requesters_in(message + "\npedido-por: bia") == {"ana", "bia"}
    assert request_message("chore: x", ()) == "chore: x"


def test_org_default_is_the_strict_one() -> None:
    org = {
        "version": 1,
        "engine": {"repo": "acme/hermes-engine", "ref": "hermes/v0.33.0"},
        "registry": "ghcr.io/acme",
        "aprovadores_padrao": ["lia"],
    }
    assert HermesOrgConfig.model_validate(org).governanca.quatro_olhos is EyesMode.ESTRITO
    for mode in EyesMode:
        found = HermesOrgConfig.model_validate({**org, "governanca": {"quatro_olhos": mode.value}})
        assert found.governanca.quatro_olhos is mode


# -------------------------------------------------------------------------- aprovação


class PRs(PeopleFakes):
    def __init__(self, people: PrPeople = NOBODY, label: Sequence[str] = ()) -> None:
        self.people, self.label = people, list(label)

    def author_and_reviews(self, number: int) -> tuple[str, list[tuple[str, str]]]:
        return "hermes-pat", [("ana", "APPROVED")]

    def current_labelers(self, number: int, label: str) -> list[str]:
        return self.label


def _state(prs: Any, dev: bool = False, **eyes: Any) -> tuple[str, ...]:
    return approval_state(prs, 1, ["ana"], dev, Eyes(**eyes)).valid


def test_dev_mode_still_allows_self_approval() -> None:
    prs = PRs(PrPeople(pushers=ANA), ["hermes-pat"])
    assert _state(prs, dev=True, code=lambda: {C1: ANA}) == ("ana", "hermes-pat")
    assert _state(prs, dev=False) == ()


def test_code_is_only_looked_up_when_it_can_decide() -> None:
    def boom() -> Mapping[str, frozenset[str]]:
        raise AssertionError

    for mode in (EyesMode.SEM_AUTORIA, EyesMode.DESLIGADO):
        assert _state(PRs(), mode=mode, code=boom) == ("ana",)
    nobody = PRs()
    nobody.author_and_reviews = lambda _n: ("hermes-pat", [])  # type: ignore[method-assign,assignment]
    assert _state(nobody, code=boom) == ()


def test_who_asked_for_the_candidate_does_not_approve_production() -> None:
    assert _state(PRs(), requesters=lambda: ANA) == ()


def test_finding_says_why_the_approval_does_not_count() -> None:
    eyes = Eyes(code=lambda: {C1: ANA})
    (found,) = production_findings(
        PRs(),  # type: ignore[arg-type]
        CONFIG.model_copy(
            update={
                "ciclo": CONFIG.ciclo.model_copy(
                    update={
                        "ambientes": tuple(
                            e.model_copy(update={"aprovadores": ("ana",)}) if e.producao else e
                            for e in CONFIG.ciclo.ambientes
                        )
                    }
                )
            }
        ),
        7,
        [overlay_path("apps-api", "prod")],
        False,
        ProductionChange(eyes=eyes),
    )
    assert (found.rule_id, "ana (escreveu 1111111)" in found.message) == ("PRD001", True)


# ----------------------------------------------------------------------------- GitHub


class Api(GitHubClient):
    """Um PR do próprio repositório, com atividade e GraphQL."""

    def __init__(self, **over: Any) -> None:
        super().__init__("t")
        head = {"ref": "hermes/promover-prod-x", "sha": "h2", "repo": {"full_name": REPO}}
        values = {
            "pr": {"user": {"login": "hermes-pat"}, "head": head},
            "activity": [
                {"activity_type": "branch_deletion", "actor": {"login": "eva"}, "after": "0"},
                {"activity_type": "push", "actor": {"login": "mal"}, "after": "h2"},
                {
                    "activity_type": "branch_creation",
                    "actor": {"login": "hermes-pat"},
                    "after": "a",
                },
            ],
            "reviews": [],
            "graphql": {},
            "asked": [],
        }
        self.__dict__.update({**values, **over})

    def get(self, path: str) -> Any:
        self.asked.append(path)
        if "/activity" in path:
            return self.activity
        return self.reviews if "/reviews" in path else self.pr

    def call(self, method: str, path: str, body: Any = None) -> Any:
        assert (method, path) == ("POST", "/graphql")
        variables = body["variables"]
        if "number" in variables:
            page = 0 if variables["after"] is None else int(variables["after"])
            return self.graphql["pages"][page]
        self.asked.append(body["query"])
        return self.graphql["commits"]


def _page(*commits: dict[str, Any], more: str | None = None) -> dict[str, Any]:
    info = {"hasNextPage": more is not None, "endCursor": more}
    found = {"pageInfo": info, "nodes": [{"commit": c} for c in commits]}
    return {"data": {"repository": {"pullRequest": {"commits": found}}}}


def _commit(message: str, *logins: str) -> dict[str, Any]:
    nodes = [{"user": {"login": u} if u else None} for u in logins]
    return {"message": message, "authors": {"nodes": nodes}, "committer": {"user": None}}


def test_people_come_from_authenticated_pushes_and_all_the_commits() -> None:
    pages = [
        _page(_commit("x\n\nPedido-por: rui", "hermes-pat"), more="1"),
        _page(_commit("y", "bia", "coautora", "")),
    ]
    prs = PullRequests(Api(graphql={"pages": pages}), REPO)
    people = prs.participants(7)
    assert people.pushers == {"hermes-pat", "mal"}  # o autor do commit é forjável; o push não
    assert people.committers == {"hermes-pat", "bia", "coautora"}
    assert people.requesters == {"rui"}


@pytest.mark.parametrize(
    "over",
    [
        {"activity": None},
        {"activity": []},
        {"activity": [{"actor": {"login": "a"}, "after": "velho"}]},
        {"activity": [{"actor": {"login": "a"}, "after": "h2"}] * 100},
        {"graphql": {"pages": [{"errors": [{"message": "x"}]}]}},
        {"graphql": {"pages": [{"data": {"repository": {"pullRequest": None}}}]}},
    ],
)
def test_incomplete_answer_is_an_error_never_nobody(over: dict[str, Any]) -> None:
    values = {"graphql": {"pages": [_page(_commit("x", "hermes-pat"))]}, **over}
    with pytest.raises(GitHubError):
        PullRequests(Api(**values), REPO).participants(7)


def test_fork_pr_counts_the_commit_authors() -> None:
    head = {"ref": "x", "sha": "h", "repo": {"full_name": "eva/servico"}}
    api = Api(pr={"head": head}, graphql={"pages": [_page(_commit("x", "eva"))]})
    people = PullRequests(api, REPO).participants(7)
    assert (people.pushers, people.committers) == (frozenset(), {"eva"})


@pytest.mark.parametrize(
    ("branch", "asked"),
    [(rollback_branch("prod", C1), "o rollback"), ("hermes/promover-prod-x", "a promoção")],
)
def test_refusal_says_what_was_asked(branch: str, asked: str) -> None:
    head = {"ref": branch, "sha": "h2", "repo": {"full_name": REPO}}
    page = _page(_commit("x\n\nPedido-por: rui", "hermes-pat"))
    people = PullRequests(Api(pr={"head": head}, graphql={"pages": [page]}), REPO).participants(7)
    state = judge(["rui"], people, {}, EyesMode.ESTRITO)
    assert state.refused == {"rui": f"pediu {asked}"}


def test_commit_people_are_authors_coauthors_and_who_opened_the_pr() -> None:
    def pull(login: str, oid: str) -> dict[str, Any]:
        return {"author": {"login": login}, "mergeCommit": {"oid": oid}}

    pulls = {"nodes": [pull("ana", C1), pull("outra", C2)]}
    answer = {"c0": {**_commit("x", "bia", "cai"), "associatedPullRequests": pulls}}
    api = Api(graphql={"commits": {"data": {"repository": answer}}})
    assert PullRequests(api, REPO).commit_people([C1]) == {C1: frozenset({"ana", "bia", "cai"})}
    lost = Api(graphql={"commits": {"data": {"repository": {"c0": None}}}})
    with pytest.raises(GitHubError):
        PullRequests(lost, REPO).commit_people([C1])


def test_approval_of_an_old_commit_does_not_count() -> None:
    def review(commit: str | None, state: str = "APPROVED") -> dict[str, Any]:
        return {"user": {"login": "ana"}, "state": state, "commit_id": commit}

    for reviews, expected in (
        ([review("h2")], "APPROVED"),
        ([review("h1")], "STALE"),
        ([review(None)], "STALE"),
        ([review("h1", "CHANGES_REQUESTED")], "CHANGES_REQUESTED"),
    ):
        _, found = PullRequests(Api(reviews=reviews), REPO).author_and_reviews(7)
        assert found == [("ana", expected)]
    ghost = {"user": None, "state": "APPROVED", "commit_id": "h2"}
    assert PullRequests(Api(reviews=[ghost]), REPO).author_and_reviews(7)[1] == []
    stale = PullRequests(Api(reviews=[review("h1")]), REPO)
    assert approval_state(stale, 7, ["ana"], False).valid == ()


# ------------------------------------------------------------------------------ pedido


@pytest.mark.parametrize(
    ("event", "expected"), [("workflow_dispatch", ("ana", "bia")), ("push", ())]
)
def test_only_a_manual_dispatch_is_a_request(
    monkeypatch: pytest.MonkeyPatch, event: str, expected: tuple[str, ...]
) -> None:
    """Quem mergeia não é quem pede: no push, o ator é quem fez o merge."""
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("GITHUB_ACTOR", "ana")
    monkeypatch.setenv("GITHUB_TRIGGERING_ACTOR", "bia")
    assert delivery_commands._requesters() == expected


def test_automation_signs_the_commits_with_who_asked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for key, value in {
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_ACTOR": "ana",
        "GITHUB_REPOSITORY": REPO,
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("GITHUB_TRIGGERING_ACTOR", raising=False)
    granted = argparse.Namespace(token="t", warning=None)
    monkeypatch.setattr(delivery_commands, "automation_token", lambda _s: granted)
    monkeypatch.setattr(delivery_commands, "org_text", lambda *_: (None, "x"))
    monkeypatch.setattr(delivery_commands, "repo_config", lambda *_, **__: CONFIG)
    state = argparse.Namespace(tip="t", repo=argparse.Namespace(read_file=lambda *_: None))
    monkeypatch.setattr(delivery_commands, "main_state", lambda *_: state)
    monkeypatch.setattr(delivery_commands, "load_quarantine", lambda *_: NO_QUARANTINE)
    auto = delivery_commands._automation(argparse.Namespace(repo=tmp_path))
    assert auto.prs.requested_by == ("ana",)  # type: ignore[union-attr]


def test_files_are_written_with_the_request() -> None:
    sent: list[str] = []

    class Hub(FakeHub):
        def call(self, method: str, path: str, body: Any = None) -> Any:
            if path.endswith("/git/commits"):
                sent.append(body["message"])
            return super().call(method, path, body)

    prs = PullRequests(Hub(), REPO, requested_by=("ana",))
    prs.open_branch_with_files(rollback_branch("prod", C1), C1, {"a": "1"}, "hermes: rollback")
    assert sent == ["hermes: rollback\n\nPedido-por: ana"]
