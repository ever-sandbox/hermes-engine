"""Pedido de repositório por issue (ADR 0038, §3): ``hermes novo-pedido`` e o workflow."""

import json
from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML

from hermes.adapters.github import GitHubClient
from hermes.domain.new_repo_request import (
    Command,
    RequestError,
    is_request,
    parse_command,
    request_data,
)
from hermes.entrypoints import cli, new_repo_request_commands
from hermes.services.org_setup import NEW_REPO_WORKFLOW, plan_setup
from tests.unit.org_fakes import FakeGitHub, org_repo_ready

ROOT = Path(__file__).resolve().parents[2]
SPEC = json.loads((ROOT / "examples/novo/single.json").read_text())
ORG_YML = """version: 1
engine: {repo: acme/hermes-engine, ref: hermes/v0.43.0}
registry: ghcr.io/acme
aprovadores_padrao: [ana]
administradores: [ana, acme*plataforma]
"""


def _body(spec: dict[str, Any] | str) -> str:
    text = spec if isinstance(spec, str) else json.dumps(spec, indent=2)
    return f"Pedido pelo portal.\n\n```json\n{text}\n```\n\n```json\n{{}}\n```\n"


# ------------------------------------------------------------------ regras puras


def test_request_comes_from_the_first_json_block_and_the_author_is_who_asked() -> None:
    data = request_data(_body({**SPEC, "pedido_por": "outra-pessoa"}), "bia")
    assert data["nome"] == SPEC["nome"]
    assert data["pedido_por"] == "bia"


@pytest.mark.parametrize(
    ("body", "fragment"),
    [("sem bloco", "não tem um bloco"), (_body("{nome:"), "não é JSON"), (_body("[1]"), "objeto")],
)
def test_unreadable_request_explains_why(body: str, fragment: str) -> None:
    with pytest.raises(RequestError, match=fragment):
        request_data(body, "bia")


@pytest.mark.parametrize(
    ("body", "command"),
    [
        ("/aprovar", Command("aprovar")),
        ("  /aprovar\nlegal", Command("aprovar")),
        ("/recusar nome fora do padrão", Command("recusar", "nome fora do padrão")),
        ("/recusar", Command("recusar")),
        ("/aprovarei", None),
        ("vou /aprovar depois", None),
        ("", None),
        (None, None),
    ],
)
def test_command_is_the_first_line(body: str | None, command: Command | None) -> None:
    assert parse_command(body) == command


@pytest.mark.parametrize(
    ("issue", "expected"),
    [
        ({"title": "hermes: criar loja", "labels": []}, True),
        ({"title": "outra coisa", "labels": [{"name": "hermes-novo-repo"}]}, True),
        ({"title": "outra coisa", "labels": []}, False),
        ({"title": "hermes: criar loja", "labels": [], "pull_request": {}}, False),
    ],
)
def test_request_is_recognized_by_label_or_title(issue: dict[str, Any], expected: bool) -> None:
    assert is_request(issue) is expected


# ------------------------------------------------------------------ comandos


class FakeIssues(GitHubClient):
    """Registra as escritas; ``memberships`` diz quem é membro de time."""

    def __init__(self, members: frozenset[str] = frozenset()) -> None:
        super().__init__(token="x")
        object.__setattr__(self, "calls", [])
        object.__setattr__(self, "members", members)

    def get(self, path: str) -> Any:
        if "/memberships/" in path:
            ok = path.rsplit("/", 1)[1] in self.members  # type: ignore[attr-defined]
            return {"state": "active"} if ok else None
        return []

    def call(self, method: str, path: str, body: Any = None) -> Any:
        self.calls.append((method, path, body))  # type: ignore[attr-defined]
        return {}

    def comments(self) -> list[str]:
        calls = self.calls  # type: ignore[attr-defined]
        return [str(b["body"]) for m, p, b in calls if m in ("POST", "PATCH") and "comments" in p]

    def labels(self) -> list[str]:
        calls = self.calls  # type: ignore[attr-defined]
        return [
            lb for m, p, b in calls if m == "POST" and p.endswith("/labels") for lb in b["labels"]
        ]

    def closed(self) -> str | None:
        calls = self.calls  # type: ignore[attr-defined]
        found = [b for m, p, b in calls if m == "PATCH" and p.endswith("/issues/7")]
        return found[-1]["state_reason"] if found else None


def _run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    event: dict[str, Any],
    gh: FakeIssues,
) -> int:
    (tmp_path / "hermes-org.yml").write_text(ORG_YML)
    (tmp_path / "evento.json").write_text(json.dumps(event))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(tmp_path / "evento.json"))
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/.github")
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "saida"))
    for name in ("HERMES_ENGINE_REF", "HERMES_WORKFLOW_REF"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(new_repo_request_commands, "client_from_env", lambda _env=None: gh)
    return cli.main(["novo-pedido", *argv])


def _issue(body: str, labels: tuple[str, ...] = (), author: str = "bia") -> dict[str, Any]:
    return {
        "number": 7,
        "title": f"hermes: criar {SPEC['nome']}",
        "body": body,
        "state": "open",
        "user": {"login": author},
        "labels": [{"name": n} for n in labels],
    }


def _comment(text: str, who: str) -> dict[str, Any]:
    return {"body": text, "user": {"login": who, "type": "User"}}


def test_valid_request_gets_the_plan_and_the_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = FakeIssues()
    event = {"issue": _issue(_body(SPEC), ("invalido",))}
    assert _run(tmp_path, monkeypatch, ["validar"], event, gh) == 0
    assert gh.labels() == ["hermes-novo-repo"]
    (plan,) = gh.comments()
    assert "## Pedido:" in plan
    assert "@bia" in plan
    assert ("DELETE", "/repos/acme/.github/issues/7/labels/invalido", None) in gh.calls  # type: ignore[attr-defined]


def test_invalid_request_gets_the_error_and_the_invalid_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = FakeIssues()
    event = {"issue": _issue(_body({**SPEC, "nome": "Nome Errado"}))}
    assert _run(tmp_path, monkeypatch, ["validar"], event, gh) == 0
    assert "invalido" in gh.labels()
    (error,) = gh.comments()
    assert "Pedido inválido" in error
    assert "`nome`" in error


def test_decided_request_is_not_validated_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = FakeIssues()
    event = {"issue": _issue("editado", ("hermes-novo-repo", "criando"))}
    assert _run(tmp_path, monkeypatch, ["validar"], event, gh) == 0
    assert gh.calls == []  # type: ignore[attr-defined]


def test_admin_approval_marks_creating_and_asks_the_next_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = FakeIssues()
    event = {
        "issue": _issue(_body(SPEC), ("hermes-novo-repo",)),
        "comment": _comment("/aprovar", "ana"),
    }
    assert _run(tmp_path, monkeypatch, ["decidir"], event, gh) == 0
    assert gh.labels() == ["aprovado", "criando"]
    assert "Aprovado por @ana" in gh.comments()[0]
    assert (tmp_path / "saida").read_text() == "criar=true\n"


def test_team_member_approves_with_the_reading_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = FakeIssues(frozenset({"caio"}))
    monkeypatch.setenv("HERMES_TOKEN_LEITURA", "leitura")
    event = {"issue": _issue(_body(SPEC)), "comment": _comment("/aprovar", "caio")}
    assert _run(tmp_path, monkeypatch, ["decidir"], event, gh) == 0
    assert "criando" in gh.labels()


def test_requester_cannot_approve_their_own_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = FakeIssues()
    event = {"issue": _issue(_body(SPEC), author="ana"), "comment": _comment("/aprovar", "ana")}
    assert _run(tmp_path, monkeypatch, ["decidir"], event, gh) == 0
    assert gh.labels() == []
    assert "quatro olhos" in gh.comments()[0]
    assert not (tmp_path / "saida").exists()


def test_non_admin_gets_a_friendly_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gh = FakeIssues(frozenset({"davi"}))  # membro do time, mas sem a App Leitura
    monkeypatch.delenv("HERMES_TOKEN_LEITURA", raising=False)
    event = {"issue": _issue(_body(SPEC)), "comment": _comment("/aprovar", "davi")}
    assert _run(tmp_path, monkeypatch, ["decidir"], event, gh) == 0
    assert gh.labels() == []
    (answer,) = gh.comments()
    assert "Obrigado, @davi" in answer
    assert "@ana" in answer


def test_admin_refusal_needs_a_reason_then_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = FakeIssues()
    event = {"issue": _issue(_body(SPEC)), "comment": _comment("/recusar", "ana")}
    _run(tmp_path, monkeypatch, ["decidir"], event, gh)
    assert "motivo" in gh.comments()[0]
    assert gh.closed() is None
    gh = FakeIssues()
    event = {"issue": _issue(_body(SPEC)), "comment": _comment("/recusar já existe", "ana")}
    _run(tmp_path, monkeypatch, ["decidir"], event, gh)
    assert gh.labels() == ["recusado"]
    assert "já existe" in gh.comments()[0]
    assert gh.closed() == "not_planned"


def test_approval_of_an_invalid_request_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = FakeIssues()
    event = {"issue": _issue("sem bloco"), "comment": _comment("/aprovar", "ana")}
    _run(tmp_path, monkeypatch, ["decidir"], event, gh)
    assert gh.labels() == ["invalido"]
    assert "inválido" in gh.comments()[0]


def test_extracted_request_trusts_the_issue_author(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = FakeIssues()
    event = {"issue": _issue(_body({**SPEC, "pedido_por": "mallory"}))}
    _run(tmp_path, monkeypatch, ["extrair", "--saida", "novo.json"], event, gh)
    assert json.loads((tmp_path / "novo.json").read_text())["pedido_por"] == "bia"


def test_conclusion_closes_on_success_and_explains_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    labels = ("hermes-novo-repo", "aprovado", "criando")
    gh = FakeIssues()
    _run(
        tmp_path,
        monkeypatch,
        ["concluir", "--resultado", "success"],
        {"issue": _issue("", labels)},
        gh,
    )
    assert gh.labels() == ["pronto"]
    assert gh.closed() == "completed"
    gh = FakeIssues()
    _run(
        tmp_path,
        monkeypatch,
        ["concluir", "--resultado", "failure"],
        {"issue": _issue("", labels)},
        gh,
    )
    assert gh.closed() is None
    assert "falhou" in gh.comments()[0]
    removed = [p for m, p, _ in gh.calls if m == "DELETE"]  # type: ignore[attr-defined]
    assert sorted(p.rsplit("/", 1)[1] for p in removed) == ["aprovado", "criando"]


# ------------------------------------------------------------------ setup org e workflow


def test_setup_org_installs_the_caller_and_the_labels() -> None:
    state = {**org_repo_ready(), "/repos/acme/.github/labels?per_page=100&page=1": []}
    steps = plan_setup(FakeGitHub(state), "acme", ORG_YML)
    caller = next(s for s in steps if s.target.endswith(NEW_REPO_WORKFLOW))
    assert caller.status == "criar"
    labels = [s.target.rsplit(" ", 1)[1] for s in steps if " etiqueta " in s.target]
    assert labels == ["hermes-novo-repo", "aprovado", "criando", "pronto", "recusado", "invalido"]


def test_setup_org_skips_the_caller_for_an_engine_without_the_workflow() -> None:
    text = ORG_YML.replace("v0.43.0", "v0.42.1")
    steps = plan_setup(FakeGitHub(org_repo_ready()), "acme", text)
    assert not any(s.target.endswith(NEW_REPO_WORKFLOW) for s in steps)


def _workflow() -> dict[str, Any]:
    found: dict[str, Any] = YAML(typ="safe").load(
        (ROOT / ".github/workflows/novo-repo.yml").read_text()
    )
    return found


def test_workflow_writes_only_issues_and_reads_the_issue_from_the_event_file() -> None:
    workflow = _workflow()
    text = (ROOT / ".github/workflows/novo-repo.yml").read_text()
    for job in workflow["jobs"].values():
        assert job["permissions"] == {"contents": "read", "issues": "write"}
        for step in job["steps"]:
            run = str(step.get("run", ""))
            assert "${{" not in run
            if "hermes" in run:
                assert "git+https://github.com/$HERMES_ENGINE_REPO@$HERMES_ENGINE_SHA" in run
    for field in ("issue.body", "issue.title }}", "comment.body }}"):
        assert field not in text.split("jobs:", 1)[1].replace("startsWith(github.event.", "")


def test_only_the_creation_job_reaches_the_governance_key() -> None:
    jobs = _workflow()["jobs"]
    with_env = [name for name, job in jobs.items() if "environment" in job]
    assert with_env == ["criar"]
    assert jobs["criar"]["environment"].endswith("|| '' }}")
    assert "HERMES_GOVERNANCA_CHAVE" not in repr(jobs["validar"]) + repr(jobs["decidir"])
    assert jobs["criar"]["needs"] == "decidir"


def test_caller_grants_what_the_workflow_asks_and_pins_the_engine() -> None:
    text = (ROOT / "src/hermes/templates/novo-repo-caller.yml.tmpl").read_text()
    caller: dict[str, Any] = YAML(typ="safe").load(text.replace("@@", "x"))
    assert caller["permissions"] == {"contents": "read", "issues": "write"}
    assert "uses: @@ENGINE_REPO@@/.github/workflows/novo-repo.yml@@@ENGINE_REF@@" in text
    assert "engine-ref: @@ENGINE_REF@@" in text
    assert caller["concurrency"]["cancel-in-progress"] is False
