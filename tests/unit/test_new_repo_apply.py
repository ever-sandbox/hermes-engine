"""``hermes novo --apply`` contra um GitHub em memória: criar, continuar e não sobrescrever."""

import base64
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.contracts.new_repo import NewRepoSpec
from hermes.entrypoints import new_repo_commands
from hermes.entrypoints.cli import main
from hermes.services.new_repo import build_tree
from hermes.services.new_repo_apply import (
    BOOTSTRAP_MESSAGE,
    COMMIT_MESSAGE,
    INITIAL_MESSAGE,
    apply_new_repo,
)
from hermes.services.new_repo_context import NewRepoContext
from hermes.services.org_setup import PRIVATE_PLAN_DETAIL

ROOT = Path(__file__).resolve().parents[2]
ORG_FILE = """version: 1
engine:
  repo: acme/hermes-engine
  ref: hermes/v0.1.0
registry: ghcr.io/acme
aprovadores_padrao: [acme*plataforma]
governanca:
  repositorios: [hermes-engine]
"""


class FakeGitHub(GitHubClient):
    """Repositórios com uma branch padrão, commits, PRs e comentários; só o que o novo usa."""

    def __init__(self, teams: tuple[str, ...] = ()) -> None:
        super().__init__("t")
        dot = {"files": {"hermes-org.yml": ORG_FILE}, "head": "c0", "msg": "init"}
        self.__dict__.update(
            repos={"acme/.github": dot},
            commits={"c0": {"files": dot["files"], "message": "init", "parents": []}},
            trees={},
            refs={},
            pulls=[],
            comments=[],
            teams=set(teams),
            writes=[],
            moves=[],
            hidden_reads=0,
        )

    # ------------------------------------------------------------------ leitura
    def get(self, path: str) -> Any:  # noqa: PLR0911
        url = urlsplit(path)
        parts = url.path.strip("/").split("/")
        if parts[:2] == ["orgs", "acme"] and parts[2] == "teams":
            return {"slug": parts[3]} if parts[3] in self.teams else None
        slug = "/".join(parts[1:3])
        repo = self.repos.get(slug)
        rest = parts[3:]
        if repo is None:
            return None
        if not rest:
            return {"html_url": f"https://github.com/{slug}", "default_branch": "main"}
        if rest[:3] == ["git", "ref", "heads"]:
            return self._ref(slug, repo, "/".join(rest[3:]))
        if rest[:2] == ["git", "commits"]:
            commit = self.commits[rest[2]]
            return {
                "message": commit["message"],
                "tree": {"sha": "t-" + rest[2]},
                "parents": [{"sha": p} for p in commit["parents"]],
            }
        if rest[0] == "contents":
            text = repo["files"].get("/".join(rest[1:])) if repo["head"] else None
            return None if text is None else {"sha": "s", "content": _b64(text)}
        if rest[0] == "pulls":
            return [p for p in self.pulls if p["repo"] == slug]
        if rest[:1] == ["issues"]:
            return [c for c in self.comments if c["issue"] == int(rest[1])]
        return None

    def _ref(self, slug: str, repo: dict[str, Any], branch: str) -> Any:
        if branch == "main":
            if self.hidden_reads:  # auto-init ainda não apareceu
                self.hidden_reads -= 1
                msg = "HTTP 409 Git Repository is empty."
                raise GitHubError(msg, 409)
            if repo["head"] is None:
                msg = "HTTP 409 Git Repository is empty."
                raise GitHubError(msg, 409)
            return {"object": {"sha": repo["head"]}}
        sha = self.refs.get((slug, branch))
        return {"object": {"sha": sha}} if sha else None

    # ------------------------------------------------------------------ escrita
    def call(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> Any:  # noqa: PLR0911
        if method == "GET":
            return self.get(path)
        self.writes.append((method, path))
        data = dict(body or {})
        parts = path.strip("/").split("/")
        if parts[:3] == ["orgs", "acme", "repos"]:
            slug = f"acme/{data['name']}"
            self._create_repo(slug, data)
            return {"html_url": f"https://github.com/{slug}", "default_branch": "main"}
        slug, rest = "/".join(parts[1:3]), parts[3:]
        repo = self.repos[slug]
        if rest[:1] == ["contents"]:
            assert repo["head"] is None
            sha = f"c{len(self.commits)}"
            files = {"/".join(rest[1:]): base64.b64decode(data["content"]).decode()}
            self.commits[sha] = {"files": files, "message": data["message"], "parents": []}
            repo.update(head=sha, files=files)
            return {}
        if rest == ["git", "trees"]:
            sha = f"t{len(self.trees)}"
            base = self.commits[data["base_tree"][2:]]["files"] if "base_tree" in data else {}
            self.trees[sha] = {**base, **{e["path"]: e["content"] for e in data["tree"]}}
            return {"sha": sha}
        if rest == ["git", "commits"]:
            sha = f"c{len(self.commits)}"
            self.commits[sha] = {
                "files": self.trees[data["tree"]],
                "message": data["message"],
                "parents": data["parents"],
            }
            return {"sha": sha}
        if rest[:3] == ["git", "refs", "heads"]:
            return self._move(slug, repo, "/".join(rest[3:]), data)
        if rest == ["git", "refs"]:
            self.refs[(slug, data["ref"].removeprefix("refs/heads/"))] = data["sha"]
            return {}
        if rest == ["pulls"]:
            number = len(self.pulls) + 1
            pr = {
                "number": number,
                "node_id": f"n{number}",
                "html_url": f"https://github.com/{slug}/pull/{number}",
                "state": "open",
                "repo": slug,
                "head": {"ref": data["head"], "repo": {"full_name": slug}},
                "body": data["body"],
            }
            self.pulls.append(pr)
            return pr
        if rest[:1] == ["issues"]:
            self.comments.append({"issue": int(rest[1]), "body": data["body"], "id": 1})
            return {}
        return {}

    def _create_repo(self, slug: str, data: dict[str, Any]) -> None:
        self.repos[slug] = {"files": {}, "head": None, "msg": None, "created": data}
        if data.get("auto_init"):  # o GitHub grava o README num commit sem pai
            sha = f"c{len(self.commits)}"
            files = {"README.md": f"# {data['name']}\n"}
            self.commits[sha] = {"files": files, "message": INITIAL_MESSAGE, "parents": []}
            self.repos[slug].update(head=sha, files=files)

    def _move(self, slug: str, repo: dict[str, Any], branch: str, data: dict[str, Any]) -> Any:
        if branch != "main":
            self.refs[(slug, branch)] = data["sha"]
            return {}
        self.moves.append(data)
        if data["force"]:
            msg = "HTTP 422 force push bloqueado por regra da org"
            raise GitHubError(msg, 422)
        new = self.commits[data["sha"]]
        assert new["parents"] == [repo["head"]], "não é fast-forward"
        repo.update(head=data["sha"], files=new["files"])
        return {}

    def history(self, slug: str) -> list[str]:
        sha, messages = self.repos[slug]["head"], []
        while sha:
            messages.append(self.commits[sha]["message"])
            sha = (self.commits[sha]["parents"] or [None])[0]
        return messages


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


SPEC = NewRepoSpec.model_validate(
    {
        "version": 1,
        "tipo": "single",
        "nome": "acme-pedidos",
        "produto": "pedidos",
        "alvos": [{"stack": "java", "banco": True}],
        "pedido_por": "alguem",
    }
)
TREE = build_tree(SPEC, NewRepoContext("acme", "acme/hermes-engine", "0.43.0", "ghcr.io/acme"))


def _apply(gh: FakeGitHub, sleeps: list[float] | None = None) -> Any:
    pauses = [] if sleeps is None else sleeps
    body = lambda missing: f"faltam {list(missing)}"  # noqa: E731
    return apply_new_repo(gh, SPEC, "acme", TREE, body, pauses.append)


def test_creates_secure_repo_with_one_commit_and_governance_pr() -> None:
    gh = FakeGitHub(teams=("squad-pedidos", "devops"))
    applied = _apply(gh)
    repo = gh.repos["acme/acme-pedidos"]
    assert repo["created"]["visibility"] == "private"
    assert repo["created"]["auto_init"] is True
    assert repo["created"]["allow_merge_commit"] is False
    assert repo["files"] == TREE  # a árvore inteira: o README do auto-init dá lugar ao nosso
    assert repo["files"]["README.md"] != "# acme-pedidos\n"
    assert gh.history("acme/acme-pedidos") == [COMMIT_MESSAGE, INITIAL_MESSAGE]
    assert [m["force"] for m in gh.moves] == [False]
    assert applied.commit == repo["head"]
    writes = {(m, p.split("/acme-pedidos", 1)[-1]) for m, p in gh.writes}
    assert ("PUT", "/vulnerability-alerts") in writes
    assert ("PUT", "/automated-security-fixes") in writes
    org_file = gh.commits[gh.refs[("acme/.github", "hermes/novo-acme-pedidos")]]["files"]
    assert "repositorios: [hermes-engine, acme-pedidos]" in org_file["hermes-org.yml"]
    assert applied.governance_pr == "https://github.com/acme/.github/pull/1"
    assert "squad-pedidos-lead" in gh.pulls[0]["body"]  # times que faltam vão no PR
    assert any("squad-pedidos-lead" in w for w in applied.warnings)
    assert applied.repo_url == "https://github.com/acme/acme-pedidos"


def test_rerun_continues_without_touching_what_is_done() -> None:
    gh = FakeGitHub()
    _apply(gh)
    head, writes = gh.repos["acme/acme-pedidos"]["head"], len(gh.writes)
    again = _apply(gh)
    assert gh.repos["acme/acme-pedidos"]["head"] == head
    assert len(gh.pulls) == 1
    assert again.governance_pr == gh.pulls[0]["html_url"]
    assert not any(p.endswith("/repos") or "/git/" in p for _, p in gh.writes[writes:])


def test_rerun_after_failure_before_the_commit_finishes_it() -> None:
    gh = FakeGitHub()
    gh.call("POST", "/orgs/acme/repos", {"name": "acme-pedidos", "auto_init": True})  # caiu aqui
    _apply(gh)
    assert gh.repos["acme/acme-pedidos"]["files"] == TREE
    assert gh.history("acme/acme-pedidos") == [COMMIT_MESSAGE, INITIAL_MESSAGE]


def test_rerun_after_the_commit_does_not_duplicate_it() -> None:
    gh = FakeGitHub()
    _apply(gh)
    _apply(gh)
    assert gh.history("acme/acme-pedidos") == [COMMIT_MESSAGE, INITIAL_MESSAGE]
    assert len(gh.moves) == 1


def test_waits_for_the_auto_init_branch() -> None:
    gh, sleeps = FakeGitHub(), []
    gh.hidden_reads = 2
    _apply(gh, sleeps)
    assert sleeps == [1.0, 2.0]
    assert gh.history("acme/acme-pedidos") == [COMMIT_MESSAGE, INITIAL_MESSAGE]


def test_empty_repo_from_an_older_version_gets_an_initial_commit_first() -> None:
    gh = FakeGitHub()
    gh.repos["acme/acme-pedidos"] = {"files": {}, "head": None, "msg": None, "created": {}}
    _apply(gh)
    assert gh.repos["acme/acme-pedidos"]["files"] == TREE
    assert gh.history("acme/acme-pedidos") == [COMMIT_MESSAGE, BOOTSTRAP_MESSAGE]
    assert [m["force"] for m in gh.moves] == [False]


def test_rerun_after_older_bootstrap_finishes_the_commit() -> None:
    gh = FakeGitHub()
    gh.repos["acme/acme-pedidos"] = {"files": {}, "head": None, "msg": None, "created": {}}
    gh.write_file("acme/acme-pedidos", "README.md", "x", BOOTSTRAP_MESSAGE)  # caiu depois disso
    _apply(gh)
    assert gh.repos["acme/acme-pedidos"]["files"] == TREE
    assert gh.history("acme/acme-pedidos") == [COMMIT_MESSAGE, BOOTSTRAP_MESSAGE]


def test_never_overwrites_a_repo_with_other_content() -> None:
    gh = FakeGitHub()
    gh.repos["acme/acme-pedidos"] = {"files": {}, "head": None, "msg": None, "created": {}}
    gh.write_file("acme/acme-pedidos", "README.md", "meu", "docs: começo")
    with pytest.raises(ValueError, match="não foi criado pelo Hermes"):
        _apply(gh)
    assert gh.repos["acme/acme-pedidos"]["files"] == {"README.md": "meu"}
    assert gh.moves == []


def test_never_overwrites_work_on_top_of_the_initial_commit() -> None:
    gh = FakeGitHub()
    gh.call("POST", "/orgs/acme/repos", {"name": "acme-pedidos", "auto_init": True})
    init = gh.repos["acme/acme-pedidos"]["head"]
    gh.commits["cx"] = {"files": {"a.txt": "x"}, "message": INITIAL_MESSAGE, "parents": [init]}
    gh.repos["acme/acme-pedidos"].update(head="cx", files={"a.txt": "x"})
    with pytest.raises(ValueError, match="não foi criado pelo Hermes"):
        _apply(gh)
    assert gh.moves == []


def test_repo_already_in_governance_opens_no_pr() -> None:
    gh = FakeGitHub()
    org = gh.repos["acme/.github"]["files"]
    org["hermes-org.yml"] = ORG_FILE.replace("[hermes-engine]", "[hermes-engine, acme-pedidos]")
    applied = _apply(gh)
    assert gh.pulls == []
    assert applied.governance_pr == ""


class _FreePlan(FakeGitHub):
    """GitHub Free: o repo nasce privado e o GitHub recusa rulesets nele (403)."""

    def get(self, path: str) -> Any:
        if path.endswith("/rulesets"):
            raise GitHubError("HTTP 403 Upgrade to GitHub Pro or make this repository public", 403)
        return super().get(path)

    def call(self, method: str, path: str, body: Any = None) -> Any:
        found = super().call(method, path, body)
        return {**found, "private": True} if path == "/orgs/acme/repos" else found


def test_free_plan_private_repo_warns_that_governance_will_not_apply() -> None:
    applied = _apply(_FreePlan())
    assert PRIVATE_PLAN_DETAIL in applied.warnings
    assert applied.governance_pr  # o pedido segue; o aviso diz o que fica de fora


class _SameIdElsewhere(FakeGitHub):
    """Org em que outro repositório já publicou uma imagem com o ID de um target do pedido."""

    def get(self, path: str) -> Any:
        if path.startswith("/orgs/acme/packages/container/"):
            name = path.rsplit("/", 1)[-1]
            return {"name": name, "repository": {"full_name": "acme/outro"}}
        return super().get(path)


def test_same_target_id_in_another_repo_is_allowed() -> None:
    """A imagem é <registry>/<repositório>/<target> (ADR 0039): o ID só é único no repositório."""
    gh = _SameIdElsewhere()
    applied = _apply(gh)
    assert "acme/acme-pedidos" in gh.repos
    assert applied.governance_pr


def test_cli_plan_writes_summary_and_tree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    org = tmp_path / "hermes-org.yml"
    org.write_text(ORG_FILE, encoding="utf-8")
    out, md = tmp_path / "arvore", tmp_path / "pedido.md"
    code = main(
        [
            "novo",
            "--spec",
            str(ROOT / "examples" / "novo" / "monorepo.json"),
            "--org",
            "acme",
            "--config",
            str(org),
            "--saida-md",
            str(md),
            "--materializar",
            str(out),
            "--versao-engine",
            "0.43.0",
        ]
    )
    assert code == 0
    printed = capsys.readouterr().out
    assert "Plano apenas" in printed
    assert "catalogo-api" in printed
    assert (out / "apps/backend/catalogo/api/pom.xml").is_file()
    assert "hermes/v0.43.0" in (out / "hermes.yml").read_text(encoding="utf-8")
    assert "<!-- hermes-novo:plano -->" in md.read_text(encoding="utf-8")


def test_cli_apply_uses_the_governance_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    org = tmp_path / "hermes-org.yml"
    org.write_text(ORG_FILE, encoding="utf-8")
    spec = tmp_path / "novo.json"
    spec.write_text(SPEC.model_dump_json(), encoding="utf-8")
    gh = FakeGitHub()
    monkeypatch.setattr(new_repo_commands, "client_from_env", lambda env=None: gh)
    monkeypatch.setattr(new_repo_commands, "setup_token_problem", lambda *_: None)
    args = ["novo", "--spec", str(spec), "--org", "acme", "--config", str(org), "--apply"]
    code = main([*args, "--issue", "7", "--versao-engine", "0.43.0"])
    assert code == 0, capsys.readouterr().err
    assert "acme/acme-pedidos" in gh.repos
    assert "<!-- hermes-novo:resultado -->" in gh.comments[0]["body"]
    assert "pull/1" in gh.comments[0]["body"]


def test_cli_refuses_a_token_the_org_does_not_accept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = tmp_path / "hermes-org.yml"
    org.write_text(ORG_FILE, encoding="utf-8")
    spec = tmp_path / "novo.json"
    spec.write_text(SPEC.model_dump_json(), encoding="utf-8")
    gh = FakeGitHub()
    monkeypatch.setattr(new_repo_commands, "client_from_env", lambda env=None: gh)
    monkeypatch.setattr(new_repo_commands, "setup_token_problem", lambda *_: "PAT recusado")
    args = ["novo", "--spec", str(spec), "--org", "acme", "--config", str(org), "--apply"]
    assert main(args) != 0
    assert "acme/acme-pedidos" not in gh.repos
