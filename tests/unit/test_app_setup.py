"""``hermes setup org``: environments das Apps, PAT de reserva, ``.github`` por PR e tags."""

from pathlib import Path
from typing import Any

import pytest

from hermes.adapters.github import GitHubError
from hermes.domain.environments import DELIVERY_ENV, policy_diff, policy_plan, protected
from hermes.entrypoints import platform_commands
from hermes.entrypoints.cli import main
from hermes.services.app_setup import DELIVERY
from hermes.services.org_proposal import proposal_step, propose
from hermes.services.org_setup import plan_setup
from hermes.services.setup_step import Step
from tests.unit.org_fakes import FakeGitHub, environment, org_repo_ready, ready_app
from tests.unit.test_org_setup_service import HERMES_YML, ORG_YML, _state

ENV = f"/repos/acme/app/environments/{DELIVERY_ENV}"
NO_PAT = ORG_YML + "  permitir_pat: false\n"
SECRET = "/orgs/acme/actions/secrets/HERMES_PAT"  # noqa: S105


def _steps(state: dict[str, Any], org: str = ORG_YML) -> dict[str, Step]:
    return {s.target: s for s in plan_setup(FakeGitHub(state), "acme", org)}


def _published(org: str) -> dict[str, Any]:
    return {"file:acme/.github:hermes-org.yml": org}


# ---------------------------------------------------------------- environment


def test_environment_is_created_with_only_the_default_branch() -> None:
    gh = FakeGitHub(_state())
    step = next(
        s for s in plan_setup(gh, "acme", ORG_YML) if s.target == "acme/app env hermes-entrega"
    )
    assert step.apply is not None
    step.apply()
    assert gh.calls == [  # type: ignore[attr-defined]
        ("PUT", ENV),
        ("POST", f"{ENV}/deployment-branch-policies"),
    ]
    body = gh.bodies[0]  # type: ignore[attr-defined]
    assert body["deployment_branch_policy"]["custom_branch_policies"] is True
    assert body["reviewers"] is None
    assert gh.bodies[1] == {"name": "main", "type": "branch"}  # type: ignore[attr-defined]


def test_lines_open_release_only_when_on() -> None:
    on = HERMES_YML.replace("  ambientes:", "  linhas_de_manutencao: true\n  ambientes:")
    detail = _steps(_state(**{"file:acme/app:hermes.yml": on}))[
        "acme/app env hermes-entrega"
    ].detail
    assert detail == "só main, release/*, release/*/*"
    assert _steps(_state())["acme/app env hermes-entrega"].detail == "só main"


def _apply_env(state: dict[str, Any]) -> FakeGitHub:
    gh = FakeGitHub(state)
    step = next(
        s for s in plan_setup(gh, "acme", ORG_YML) if s.target == "acme/app env hermes-entrega"
    )
    assert step.apply is not None
    step.apply()
    return gh


def test_policies_the_hermes_made_and_no_longer_wants_are_removed() -> None:
    state = _state(**environment(("main", "release/*", "release/*/*"), ENV))
    step = _steps(state)["acme/app env hermes-entrega"]
    assert step.status == "atualizar"
    assert "-release/*" in step.detail
    calls = _apply_env(state).calls  # type: ignore[attr-defined]
    assert ("DELETE", f"{ENV}/deployment-branch-policies/2") in calls
    assert ("DELETE", f"{ENV}/deployment-branch-policies/3") in calls


def test_foreign_branch_and_tag_policies_are_kept_and_reported() -> None:
    state = _state(**environment(("*", "main"), ENV))
    state[f"{ENV}/deployment-branch-policies?per_page=100"]["branch_policies"].append(
        {"id": 7, "name": "v*", "type": "tag"}
    )
    steps = _steps(state)
    assert steps["acme/app env hermes-entrega"].status == "ok"
    assert steps["acme/app env hermes-entrega branch *"].status == "pendente"
    assert "não criada pelo Hermes" in steps["acme/app env hermes-entrega tag v*"].detail
    plan = policy_plan(
        state[f"{ENV}/deployment-branch-policies?per_page=100"]["branch_policies"], ["main"]
    )
    assert plan.extra == []
    assert plan.foreign == ["branch *", "tag v*"]


REVIEWERS = [
    {
        "type": "required_reviewers",
        "prevent_self_review": True,
        "reviewers": [{"type": "Team", "reviewer": {"id": 42}}],
    },
    {"type": "wait_timer", "wait_timer": 5},
]


def test_reviewers_and_wait_timer_are_kept_with_a_warning() -> None:
    state = _state(**environment(("main",), ENV))
    state[ENV] = {**state[ENV], "protection_rules": REVIEWERS}
    step = _steps(state)["acme/app env hermes-entrega"]
    assert step.status == "pendente"
    assert step.apply is None
    assert "revisores obrigatórios" in step.detail
    assert "admin" in step.detail


def test_fixing_an_environment_keeps_its_reviewers() -> None:
    state = _state(**environment(("main",), ENV))
    state[ENV] = {
        "deployment_branch_policy": {"protected_branches": True, "custom_branch_policies": False},
        "protection_rules": REVIEWERS,
    }
    step = _steps(state)["acme/app env hermes-entrega"]
    assert step.status == "atualizar"
    assert "branches protegidas → branches listadas" in step.detail
    gh = _apply_env(state)
    body = gh.bodies[0]  # type: ignore[attr-defined]
    assert body["reviewers"] == [{"type": "Team", "id": 42}]
    assert body["wait_timer"] == 5
    assert body["prevent_self_review"] is True


@pytest.mark.parametrize(
    "env",
    [
        None,
        {"deployment_branch_policy": None},
        {"deployment_branch_policy": {"protected_branches": True, "custom_branch_policies": False}},
        {
            "deployment_branch_policy": {"custom_branch_policies": True},
            "protection_rules": [{"type": "required_reviewers"}],
        },
    ],
)
def test_unprotected_environment_is_not_ok(env: dict[str, Any] | None) -> None:
    assert not protected(env)


def test_tag_policy_is_always_extra() -> None:
    assert policy_diff([{"id": 4, "name": "main", "type": "tag"}], ["main"]) == (["main"], [4])


def test_switch_is_created_only_with_environment_key_and_client_id() -> None:
    state = {**_state(), **ready_app("acme/app", DELIVERY)}
    del state["/repos/acme/app/actions/variables/HERMES_ENTREGA_AMBIENTE"]
    target = "acme/app variable HERMES_ENTREGA_AMBIENTE"
    assert _steps(state)[target].status == "criar"
    del state[f"{ENV}/secrets/{DELIVERY.secret}"]
    steps = _steps(state)
    assert target not in steps
    assert "HERMES_ENTREGA_CHAVE" in steps["acme/app App Hermes Entrega"].detail


def test_key_outside_the_environment_is_reported() -> None:
    state = _state(**{"/orgs/acme/actions/secrets/HERMES_ENTREGA_CHAVE": {}})
    assert "apague" in _steps(state)["acme/app secret HERMES_ENTREGA_CHAVE"].detail


def test_engine_and_org_repo_never_get_the_delivery_key() -> None:
    org = ORG_YML.replace("[app, vazio, sumido]", "[app, hermes-engine]")
    state = _state(**org_repo_ready())
    state["/repos/acme/hermes-engine/branches"] = [{"name": "main"}]
    state["file:acme/hermes-engine:hermes.yml"] = HERMES_YML
    targets = set(_steps(state, org))
    assert "acme/app env hermes-entrega" in targets
    assert "acme/hermes-engine env hermes-entrega" not in targets
    assert "acme/.github env hermes-entrega" not in targets


@pytest.mark.parametrize("what", ["secret", "variable"])
def test_forbidden_reads_are_pending_not_a_crash_nor_ready(what: str) -> None:
    state = {**_state(**org_repo_ready(), **_published(ORG_YML)), **ready_app("acme/app", DELIVERY)}
    path = {
        "secret": f"{ENV}/secrets/{DELIVERY.secret}",
        "variable": "/repos/acme/app/actions/variables/HERMES_ENTREGA_AMBIENTE",
    }[what]
    state[path] = GitHubError("x", 403)
    steps = _steps(state, NO_PAT)
    assert steps["acme/app token"].status == "recusado"
    assert any(s.status == "pendente" and "sem permissão" in s.detail for s in steps.values())
    state[path] = GitHubError("x", 500)
    with pytest.raises(GitHubError):
        _steps(state, NO_PAT)


# ---------------------------------------------------------------- tags e .github


def test_engine_tags_cannot_be_moved_or_deleted() -> None:
    state = _state(**org_repo_ready())
    state["/repos/acme/hermes-engine/rulesets"] = []
    step = _steps(state)["acme/hermes-engine ruleset das tags"]
    wanted = step.apply.args[2]  # type: ignore[union-attr]
    assert wanted["target"] == "tag"
    assert wanted["bypass_actors"] == []
    assert wanted["conditions"]["ref_name"]["include"] == ["refs/tags/hermes/v*"]
    assert {r["type"] for r in wanted["rules"]} == {"deletion", "update", "non_fast_forward"}


def test_engine_of_another_org_is_skipped() -> None:
    org = ORG_YML.replace("acme/hermes-engine", "outra/hermes-engine")
    assert _steps(_state(), org)["outra/hermes-engine ruleset das tags"].status == "pular"


RULES = "/repos/acme/.github/rules/branches/main?per_page=100"
HEAD = "/repos/acme/.github/git/ref/heads/main"


PULLS = "/repos/acme/.github/pulls?state=open&per_page=100&page=1"
GOV = "acme/.github:.github/workflows/hermes-governanca.yml"


def _org_files(**files: str) -> dict[str, Any]:
    return {f"file:acme/.github:{path}": text for path, text in files.items()}


def _pr_ref(state: dict[str, Any]) -> list[Any]:
    gh = FakeGitHub({**state, HEAD: {"object": {"sha": "a" * 40}}})
    steps = {s.target: s for s in plan_setup(gh, "acme", ORG_YML)}
    steps["acme/.github PR"].apply()  # type: ignore[misc]
    calls = gh.calls  # type: ignore[attr-defined]
    assert not any(method == "WRITE" for method, _ in calls)
    return [
        (m, p, b)
        for (m, p), b in zip(calls, gh.bodies, strict=True)  # type: ignore[attr-defined]
        if "/git/ref" in p and m != "GET"
    ]


@pytest.mark.parametrize("rules", [[{"type": "pull_request"}], []])
def test_org_repo_always_gets_a_pull_request_never_a_direct_write(rules: list[Any]) -> None:
    state = _state(**org_repo_ready(), **{RULES: rules})
    steps = _steps(state)
    assert steps["acme/.github:hermes-org.yml"].apply is None
    assert steps["acme/.github PR"].status == "criar"
    refs = _pr_ref(state)
    assert refs == [
        (
            "POST",
            "/repos/acme/.github/git/refs",
            {"ref": "refs/heads/hermes/governanca", "sha": "commits-novo"},
        )
    ]


def test_existing_file_not_made_by_hermes_is_left_alone() -> None:
    state = _state(
        **org_repo_ready(),
        **_org_files(
            **{
                ".github/workflows/hermes-governanca.yml": "name: nosso\non: push\n",
                "hermes-org.yml": "qualquer: coisa\n",
            }
        ),
    )
    steps = _steps(state)
    for target in (GOV, "acme/.github:hermes-org.yml"):
        assert steps[target].status == "pendente"
        assert "mescle à mão" in steps[target].detail
    assert "acme/.github PR" not in steps  # nada do Hermes a propor


def test_file_with_the_hermes_mark_is_updated_by_pull_request() -> None:
    old = "# Gerado por hermes setup org (ADR 0022). Versão antiga.\nname: hermes-governanca\n"
    state = _state(
        **org_repo_ready(),
        **_org_files(**{".github/workflows/hermes-governanca.yml": old, "hermes-org.yml": ORG_YML}),
    )
    steps = _steps(state)
    assert steps[GOV].status == "atualizar"
    assert steps[GOV].apply is None
    assert "pelo PR abaixo (+" in steps[GOV].detail
    assert steps["acme/.github:hermes-org.yml"].status == "ok"
    assert GOV.split(":", 1)[1] in steps["acme/.github PR"].detail


def test_missing_org_repo_is_pending_not_a_crash() -> None:
    assert _steps(_state())["acme/.github"].status == "pendente"


def _open_pr(branch: str, number: int = 4) -> dict[str, Any]:
    return {"number": number, "head": {"ref": branch, "repo": {"full_name": "acme/.github"}}}


def test_open_proposal_gets_a_normal_commit_never_a_forced_one() -> None:
    state: dict[str, Any] = {
        HEAD: {"object": {"sha": "a" * 40}},
        "/repos/acme/.github/git/ref/heads/hermes/governanca": {"object": {"sha": "b" * 40}},
        PULLS: [_open_pr("hermes/governanca")],
    }
    gh = FakeGitHub(state)
    propose(gh, "acme/.github", {"hermes-org.yml": "x"})
    calls = gh.calls  # type: ignore[attr-defined]
    assert ("POST", "/repos/acme/.github/pulls") not in calls
    patch = calls.index(("PATCH", "/repos/acme/.github/git/refs/heads/hermes/governanca"))
    assert gh.bodies[patch]["force"] is False  # type: ignore[attr-defined]


def test_proposal_with_someone_elses_commit_is_not_touched() -> None:
    compare = "/repos/acme/.github/compare/main...hermes%2Fgovernanca"
    state: dict[str, Any] = {
        HEAD: {"object": {"sha": "a" * 40}},
        "/repos/acme/.github/git/ref/heads/hermes/governanca": {"object": {"sha": "b" * 40}},
        PULLS: [_open_pr("hermes/governanca")],
        compare: {"commits": [{"commit": {"message": "ajuste à mão"}}]},
    }
    gh = FakeGitHub(state)
    step = proposal_step(gh, "acme/.github", {"hermes-org.yml": "x"})
    assert step.status == "criar"
    assert "hermes/governanca-aaaaaaa" in step.detail
    assert "#4 tem commits de outra pessoa" in step.detail
    step.apply()  # type: ignore[misc]
    calls = gh.calls  # type: ignore[attr-defined]
    assert not any(m == "PATCH" for m, _ in calls)
    refs = [b for (_, p), b in zip(calls, gh.bodies, strict=True) if p.endswith("/git/refs")]  # type: ignore[attr-defined]
    assert refs == [{"ref": "refs/heads/hermes/governanca-aaaaaaa", "sha": "commits-novo"}]


def test_leftover_branch_without_pull_request_is_never_rewritten() -> None:
    state: dict[str, Any] = {
        HEAD: {"object": {"sha": "a" * 40}},
        "/repos/acme/.github/git/ref/heads/hermes/governanca": {"object": {"sha": "b" * 40}},
    }
    step = proposal_step(FakeGitHub(state), "acme/.github", {"hermes-org.yml": "x"})
    assert "novo PR em hermes/governanca-aaaaaaa" in step.detail
    state["/repos/acme/.github/git/ref/heads/hermes/governanca-aaaaaaa"] = {}
    step = proposal_step(FakeGitHub(state), "acme/.github", {"hermes-org.yml": "x"})
    assert (step.status, step.apply) == ("pendente", None)
    assert "apague" in step.detail


def test_org_ruleset_can_be_left_to_the_org() -> None:
    state = _state(**org_repo_ready())
    state["/repos/acme/.github/rulesets"] = [{"id": 8, "name": "protecao-da-org"}]
    org = ORG_YML + "  ruleset_org: false\n"
    step = _steps(state, org)["acme/.github ruleset"]
    assert (step.status, step.apply) == ("pular", None)
    created = _steps(state)["acme/.github ruleset"]
    assert created.status == "criar"
    assert created.apply.args[:2] == ("POST", "/repos/acme/.github/rulesets")  # type: ignore[union-attr]


# ---------------------------------------------------------------- PAT de reserva


def test_pat_is_not_required_and_never_suggested_for_everyone() -> None:
    for step in plan_setup(FakeGitHub(_state()), "acme", ORG_YML):
        assert "HERMES_PAT --org" not in step.detail
        assert ".pat" not in step.detail
    assert _steps(_state())["secret HERMES_PAT"].status == "ok"


def test_turning_pat_off_lists_repos_without_app() -> None:
    state = _state(**org_repo_ready(), **_published(ORG_YML))
    steps = _steps(state, NO_PAT)
    assert steps["acme/app token"].status == "recusado"
    assert "acme/.github token" not in steps  # a App de governança está pronta
    ready = {**state, **ready_app("acme/app", DELIVERY)}
    assert "acme/app token" not in _steps(ready, NO_PAT)


def test_turning_pat_off_without_governance_app_would_lock_the_job() -> None:
    state = {**_state(**_published(ORG_YML)), **ready_app("acme/app", DELIVERY)}
    assert _steps(state, NO_PAT)["acme/.github token"].status == "recusado"


def test_pat_already_off_only_reminds() -> None:
    state = _state(**org_repo_ready(), **_published(NO_PAT), **{SECRET: {}})
    steps = _steps(state, NO_PAT)
    assert steps["acme/app token"].status == "pendente"
    assert steps["secret HERMES_PAT"].status == "pendente"
    assert "revogue" in steps["secret HERMES_PAT"].detail


def test_unreadable_secret_is_not_reported_as_absent() -> None:
    state = _state(**_published(NO_PAT), **{SECRET: GitHubError("x", 403)})
    assert "confira à mão" in _steps(state, NO_PAT)["secret HERMES_PAT"].detail


def _setup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, gh: FakeGitHub, org: str, *extra: str
) -> int:
    monkeypatch.setattr(platform_commands, "client_from_env", lambda *_: gh)
    file = tmp_path / "hermes-org.yml"
    file.write_text(org)
    return main(["setup", "org", "acme", "--config", str(file), *extra])


def test_apply_refuses_to_turn_pat_off_without_apps(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub(_state(**_published(ORG_YML)), "ghs_app")
    assert _setup(monkeypatch, tmp_path, gh, NO_PAT, "--apply") == 3
    assert gh.calls == []  # type: ignore[attr-defined]
    assert "recusado" in capsys.readouterr().out
    assert _setup(monkeypatch, tmp_path, gh, NO_PAT, "--apply", "--sem-pat-mesmo-assim") == 0
    assert gh.calls != []  # type: ignore[attr-defined]


@pytest.mark.parametrize("token", ["ghp_x", "github_pat_x", "gho_x", "ghu_x", "x", "ghs_"])
def test_setup_refuses_personal_tokens_when_pat_is_off(
    token: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state = _state(**org_repo_ready(), **_published(NO_PAT))
    # A config local não liga o PAT de volta: vale a publicada.
    assert _setup(monkeypatch, tmp_path, FakeGitHub(state, token), ORG_YML, "--apply") == 3
    assert "token recusado" in capsys.readouterr().err
    assert _setup(monkeypatch, tmp_path, FakeGitHub(state, "ghs_app"), NO_PAT) == 0


def test_setup_in_actions_refuses_an_unreadable_org_file_and_the_actions_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_actions")
    assert _setup(monkeypatch, tmp_path, FakeGitHub(_state(), "ghs_app"), ORG_YML) == 3
    published = _state(**_published(ORG_YML))
    assert _setup(monkeypatch, tmp_path, FakeGitHub(published, "ghs_actions"), ORG_YML) == 3
    assert _setup(monkeypatch, tmp_path, FakeGitHub(published, "ghs_app"), ORG_YML) == 0
    assert _setup(monkeypatch, tmp_path, FakeGitHub(published, "ghp_x"), ORG_YML) == 0


def test_governance_summary_lists_what_changes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    summary = tmp_path / "resumo.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    state = _state(**{"/orgs/acme/actions/variables/HERMES_REGISTRY": {"value": "ghcr.io/velho"}})
    assert _setup(monkeypatch, tmp_path, FakeGitHub(state, "ghs_app"), ORG_YML) == 0
    text = summary.read_text()
    assert "só o plano" in text
    assert "`variable HERMES_REGISTRY` 'ghcr.io/velho' → 'ghcr.io/acme'" in text
