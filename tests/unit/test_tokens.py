"""Token de automação: App preferida, PAT de reserva e ``permitir_pat: false`` (ADR 0027)."""

import json
from pathlib import Path
from typing import Any

import pytest

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.engine_ref import identity_problem
from hermes.domain.findings import ExitCode, Finding, FindingClass, Severity
from hermes.domain.tokens import TokenKind, fallback_warning, refusal, token_kind
from hermes.entrypoints import tokens
from hermes.entrypoints.cli import main
from hermes.entrypoints.delivery_commands import _off_default_branch
from hermes.entrypoints.tokens import (
    Automation,
    automation_token,
    engine_identity_problem,
    pull_requests,
)
from hermes.services.team_approvers import team_warning
from tests.unit.test_org_setup_service import HERMES_YML, ORG_YML

NO_PAT = ORG_YML + "  permitir_pat: false\n"
PERSONAL = ["ghp_abc", "github_pat_abc", "gho_abc", "ghu_abc"]


@pytest.mark.parametrize("token", ["ghs_abc", "ghs_" + "x" * 600, "ghs_eyJhbGciOi.eyJpc3M.sig-_"])
def test_installation_token_of_any_length(token: str) -> None:
    assert token_kind(token) is TokenKind.INSTALLATION
    assert refusal(token, "ghs_actions", allow_pat=False) is None


@pytest.mark.parametrize("token", [*PERSONAL, "ghr_x", "x", "ghs_", "GHS_x", " ghs_x", "a" * 40])
def test_everything_else_is_refused_without_pat(token: str) -> None:
    assert token_kind(token) is not TokenKind.INSTALLATION
    assert refusal(token, None, allow_pat=False) is not None
    assert refusal(token, None, allow_pat=True) is None


@pytest.mark.parametrize("allow", [True, False])
def test_actions_token_is_never_accepted(allow: bool) -> None:
    assert refusal("ghs_same", "ghs_same", allow) is not None


def test_warning_says_which_case() -> None:
    assert fallback_warning("ghs_x", "failure") is None
    assert "falhou" in (fallback_warning("ghp_x", "failure") or "")
    for outcome in ("skipped", ""):
        assert "não está configurada" in (fallback_warning("ghp_x", outcome) or "")


class _Org(GitHubClient):
    def read_file(self, repo: str, path: str) -> tuple[str, str] | None:
        assert (repo, path) == ("acme/.github", "hermes-org.yml")
        text = PUBLISHED.get("text")
        return (text, "s") if text is not None else None

    def get(self, path: str) -> Any:
        found = SEEN.get(path)
        if isinstance(found, Exception):
            raise found
        return found


PUBLISHED: dict[str, str | None] = {}


@pytest.fixture(autouse=True)
def _actions(monkeypatch: pytest.MonkeyPatch) -> None:
    PUBLISHED["text"] = ORG_YML
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_actions")
    monkeypatch.setattr(tokens, "client_from_env", lambda *_: _Org(token="x"))


def _grant(monkeypatch: pytest.MonkeyPatch, token: str | None, outcome: str = "") -> Any:
    monkeypatch.setenv("HERMES_TOKEN", token or "")
    monkeypatch.setenv("HERMES_APP_RESULTADO", outcome)
    return automation_token("acme/app")


def test_only_pat_works_with_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    granted = _grant(monkeypatch, "ghp_x", "skipped")
    assert isinstance(granted, Automation)
    assert "não está configurada" in (granted.warning or "")


def test_only_app_works_without_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    for text in (ORG_YML, NO_PAT):
        PUBLISHED["text"] = text
        assert _grant(monkeypatch, "ghs_app", "success") == Automation("ghs_app")


def test_failed_app_falls_back_to_pat_with_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    granted = _grant(monkeypatch, "github_pat_x", "failure")
    assert "falhou" in (granted.warning or "")


@pytest.mark.parametrize("token", [*PERSONAL, "qualquer"])
@pytest.mark.parametrize("outcome", ["success", "failure", "skipped"])
def test_pat_off_refuses_by_real_type(
    token: str, outcome: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    PUBLISHED["text"] = NO_PAT
    assert _grant(monkeypatch, token, outcome) is ExitCode.BLOCKED_BY_POLICY
    err = capsys.readouterr().err
    assert "permitir_pat: false" in err
    assert token not in err.replace("desconhecido", "")


def test_empty_and_actions_tokens_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    for text in (ORG_YML, NO_PAT):
        PUBLISHED["text"] = text
        assert _grant(monkeypatch, None) is ExitCode.INFRASTRUCTURE_ERROR
        assert _grant(monkeypatch, "ghs_actions") is ExitCode.BLOCKED_BY_POLICY


@pytest.mark.parametrize("token", ["ghs_app", "ghp_x"])
def test_unreadable_org_in_actions_fails_closed(
    token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    PUBLISHED["text"] = None
    with pytest.raises(GitHubError, match=r"hermes-org\.yml"):
        _grant(monkeypatch, token)


SEEN: dict[str, Any] = {}


@pytest.fixture
def no_org(monkeypatch: pytest.MonkeyPatch) -> None:
    """HERMES_SEM_ORG=true e nenhum hermes-org.yml legível."""
    monkeypatch.setenv("HERMES_SEM_ORG", "true")
    PUBLISHED["text"] = None
    SEEN.clear()
    SEEN["/users/acme"] = {"type": "Organization"}


VARIABLES = "/repos/acme/app/actions/organization-variables?per_page=30&page="
OTHER = [{"name": f"V{n}", "value": "true"} for n in range(30)]
OPT_OUT = {"name": "HERMES_SEM_ORG", "value": "true"}


@pytest.mark.usefixtures("no_org")
@pytest.mark.parametrize(
    "seen",
    [
        {"/users/acme": {"type": "User"}},
        {"/repos/acme/.github": {}},  # legível, e sem o arquivo
        {VARIABLES + "1": {"variables": [OPT_OUT]}},
        {VARIABLES + "1": {"variables": OTHER}, VARIABLES + "2": {"variables": [OPT_OUT]}},
    ],
)
def test_without_org_on_purpose_there_is_no_policy(
    monkeypatch: pytest.MonkeyPatch, seen: dict[str, Any]
) -> None:
    SEEN.update(seen)
    assert isinstance(_grant(monkeypatch, "ghp_x"), Automation)
    PUBLISHED["text"] = NO_PAT  # legível, vale a política
    assert _grant(monkeypatch, "ghp_x") is ExitCode.BLOCKED_BY_POLICY


@pytest.mark.usefixtures("no_org")
@pytest.mark.parametrize(
    "found",
    [
        None,
        GitHubError("x", 403),
        {"variables": OTHER[:3]},
        {"variables": [{"name": "HERMES_SEM_ORG", "value": "false"}]},
    ],
)
def test_repository_variable_does_not_skip_the_policy_of_a_hidden_org(
    monkeypatch: pytest.MonkeyPatch, found: Any
) -> None:
    """404 no .github pode ser só privado: com PAT, a desistência tem de ser da org."""
    SEEN[VARIABLES + "1"] = found
    with pytest.raises(GitHubError, match="variable da org"):
        _grant(monkeypatch, "ghp_x")
    assert _grant(monkeypatch, "ghs_app") == Automation("ghs_app")  # a App sempre é aceita


@pytest.mark.usefixtures("no_org")
def test_reading_app_proves_that_there_is_an_org(monkeypatch: pytest.MonkeyPatch) -> None:
    SEEN["/users/acme"] = {"type": "User"}
    monkeypatch.setenv("HERMES_LEITURA_CONFIGURADA", "true")
    for token in ("ghp_x", "ghs_app"):
        with pytest.raises(GitHubError, match="App Hermes Leitura"):
            _grant(monkeypatch, token)


def test_invalid_org_file_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    PUBLISHED["text"] = "version: 1\n"
    with pytest.raises(ContractError):
        _grant(monkeypatch, "ghs_app")


def test_repo_file_cannot_override_and_local_org_file_is_ignored(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nem o hermes.yml nem um hermes-org.yml no checkout (o PR) mudam a decisão."""
    for text in ("permitir_pat: true\n", "governanca: {permitir_pat: true}\n"):
        with pytest.raises(ContractError):
            parse_contract(HERMES_YML + text, "hermes.yml", HermesRepoConfig)
    PUBLISHED["text"] = NO_PAT
    (tmp_path / "hermes-org.yml").write_text(ORG_YML)
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "hermes-org.yml").write_text(ORG_YML)
    (tmp_path / "hermes.yml").write_text(HERMES_YML)
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/app")
    monkeypatch.setenv("HERMES_TOKEN", "ghp_x")
    args = ["--repo", str(tmp_path), "--ambiente", "prod"]
    assert main(["promote", *args]) == 3
    assert main(["rollback", *args]) == 3
    assert "permitir_pat: false" in capsys.readouterr().err


# ---------------------------------------------------------------- disparo manual


def test_dispatch_off_the_default_branch_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"repository": {"default_branch": "main"}}))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    for ref, refused in (
        ("refs/heads/x", True),
        ("refs/tags/main", True),
        ("refs/heads/main", False),
    ):
        monkeypatch.setenv("GITHUB_REF", ref)
        assert _off_default_branch() is refused
    monkeypatch.setenv("GITHUB_REF", "refs/heads/x")
    assert main(["promote", "--ambiente", "prod"]) == 3
    assert main(["rollback", "--ambiente", "prod"]) == 3
    event.write_text("{}")
    assert _off_default_branch()


# ---------------------------------------------------------------- identidade do engine

WF = "acme/hermes-engine/.github/workflows/ci.yml@refs/tags/hermes/v0.32.0"


def test_engine_ref_must_be_the_tag_of_the_running_workflow() -> None:
    assert identity_problem("hermes/v0.32.0", WF) is None
    for ref in ("hermes/v0.31.0", "main", "a" * 40, "hermes/v0.32.0\n", 'hermes/v0.32.0"; id; "'):
        assert identity_problem(ref, WF) is not None
    assert identity_problem("hermes/v0.32.0x", WF + "x") is not None
    for wf in (WF.replace("tags", "heads"), WF.split("@", maxsplit=1)[0] + "@" + "a" * 40, ""):
        assert identity_problem("hermes/v0.32.0", wf) is not None


def test_cli_refuses_a_mismatched_engine(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HERMES_WORKFLOW_REF", WF)
    monkeypatch.setenv("HERMES_ENGINE_REF", "hermes/v0.1.0")
    assert main(["ci"]) == 2
    assert "engine-ref" in capsys.readouterr().err


def test_the_engine_calling_its_own_workflow_by_relative_path_has_no_version_to_check() -> None:
    own = "acme/hermes-engine/.github/workflows/quebra-vidro.yml@refs/heads/main"
    env = {"HERMES_WORKFLOW_REF": own, "HERMES_ENGINE_REF": "main"}
    assert engine_identity_problem({**env, "GITHUB_REPOSITORY": "acme/hermes-engine"}) is None
    # Outro repositório chamando o engine continua tendo de usar a tag.
    assert engine_identity_problem({**env, "GITHUB_REPOSITORY": "acme/loja"}) is not None
    assert engine_identity_problem(env) is not None


# ---------------------------------------------------------------- aprovador por time


def _teams_config() -> HermesRepoConfig:
    text = HERMES_YML.replace("producao: true", "producao: true, aprovadores: ['acme*lideres']")
    return parse_contract(text, "hermes.yml", HermesRepoConfig)


def test_team_warning_only_when_an_approval_waits_and_teams_are_unreadable() -> None:
    waiting = Finding("PRD001", Severity.BLOCK, FindingClass.POLICY, "x", "y")
    other = Finding("CMT001", Severity.BLOCK, FindingClass.POLICY, "x", "y")
    config = _teams_config()
    (found,) = team_warning(config, [waiting], False)
    assert (found.rule_id, found.severity) == ("APR001", Severity.WARN)
    assert team_warning(config, [waiting], True) == []
    assert team_warning(config, [other], False) == []
    assert team_warning(parse_contract(HERMES_YML, "h", HermesRepoConfig), [waiting], False) == []


LEITURA = "leitura"


class _Members(GitHubClient):
    def get(self, path: str) -> Any:
        return {"state": "active"} if self.token == LEITURA and "/teams/" in path else None


def test_reader_is_used_only_for_teams(monkeypatch: pytest.MonkeyPatch) -> None:
    gh, reader = _Members(token="actions"), _Members(token="leitura")
    assert not PullRequests(gh, "acme/app").is_team_member("acme", "lideres", "ana")
    prs = PullRequests(gh, "acme/app", reader)
    assert prs.is_team_member("acme", "lideres", "ana")
    assert prs.summary(1) is None  # o resto segue com o GITHUB_TOKEN
    assert pull_requests("acme/app").reader is None
    monkeypatch.setenv("HERMES_TOKEN_LEITURA", "leitura")
    assert pull_requests("acme/app").reader is not None
