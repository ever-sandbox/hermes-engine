"""Promoção sob demanda (``hermes promote --ambiente``): recusas e o mesmo PR da cadeia."""

from pathlib import Path
from typing import Any

import pytest

from hermes.adapters.github_prs import BranchPr
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import dump_yaml
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.findings import ExitCode
from hermes.domain.overlay_images import ImageRef
from hermes.domain.promotion import Origin, origin_path, overlay_path
from hermes.domain.release import Candidate, candidate_path
from hermes.services.candidate import ReleaseContext
from hermes.services.on_demand import promote_on_demand, requested_targets
from hermes.services.pr_texts import ManualRequest
from tests.unit.pr_fakes import BranchFakes

D1, D2, D3 = ("sha256:" + c * 64 for c in "123")
SHA = "a" * 40
CONFIG = HermesRepoConfig.model_validate(
    {
        "version": 2,
        "produto": "loja",
        "ciclo": {
            "ambientes": [
                {"nome": "dev", "automatico": True},
                {"nome": "qa", "promove_de": "dev", "automatico": True},
                {"nome": "homolog", "promove_de": "qa"},
                {"nome": "prod", "promove_de": "homolog", "producao": True, "aprovadores": ["ana"]},
            ]
        },
        "seguranca": {"nivel": "wood"},
        "engine": {"ref": "hermes/v0.5.0"},
    }
)
ASKED = ManualRequest("maria", "cliente pediu a correção hoje")


class FakePRs(BranchFakes):
    repo = "acme/servico"
    reviews_asked: list[tuple[int, tuple[str, ...], tuple[str, ...]]]

    def request_reviews(self, number: int, users: Any, teams: Any) -> str:
        if not hasattr(self, "reviews_asked"):
            self.reviews_asked = []
        self.reviews_asked.append((number, tuple(users), tuple(teams)))
        return f"PR #{number}: revisão pedida"

    def __init__(self, open_prs: list[tuple[int, str]] | None = None) -> None:
        self.files: dict[str, str] = {}
        self.calls: list[str] = []
        self.bodies: list[str] = []
        self.open = open_prs or []
        self.branches: set[str] = {b for _, b in self.open}

    def open_branch_with_files(self, branch: str, sha: str, files: Any, message: str) -> None:
        self.files = dict(files)
        self.calls.append(f"branch {branch}")

    def complete_branch(self, branch: str, sha: str, files: Any, message: str) -> None:
        self.files = dict(files)
        self.calls.append(f"completa {branch}")

    def pr_for_branch(self, branch: str) -> BranchPr | None:
        found = [n for n, b in self.open if b == branch]
        return BranchPr(found[0], "node", "https://example/pr/15", "open") if found else None

    def open_prs_with_prefix(self, prefix: str) -> list[tuple[int, str]]:
        return [(n, b) for n, b in self.open if b.startswith(prefix)]

    def branch_exists(self, branch: str) -> bool:
        return branch in self.branches

    def create(self, branch: str, base: str, title: str, body: str) -> tuple[int, str, str]:
        self.calls.append(f"pr {title}")
        self.bodies.append(body)
        return 20, "node", "https://example/pr/20"

    def update(self, number: int, title: str, body: str) -> str:
        self.calls.append(f"update #{number} {title}")
        self.bodies.append(body)
        return f"https://example/pr/{number}"

    def delete_closed_branches(self, prefix: str) -> list[str]:
        return []

    def close_open_with_prefix(
        self, prefix: str, keep: int, comment: str, label: Any = None
    ) -> list[int]:
        closed = [n for n, b in self.open if b.startswith(prefix) and n != keep]
        self.calls += [f"close #{n}" for n in closed]
        return closed

    def enable_auto_merge(self, node_id: str) -> None:
        self.calls.append("auto-merge")


def _overlay(root: Path, target: str, env: str, digest: str) -> None:
    path = root / overlay_path(target, env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"images:\n- name: ghcr.io/acme/{target}\n  digest: {digest}\n")


def _ctx(**kwargs: Any) -> ReleaseContext:
    return ReleaseContext(SHA, "main", requested=ASKED, **kwargs)


def _run(root: Path, env: str, prs: FakePRs | None = None, **kwargs: Any) -> Any:
    fake = prs or FakePRs()
    result = promote_on_demand(fake, Worktree(root), CONFIG, _ctx(**kwargs), env)  # type: ignore[arg-type]
    return result, fake


@pytest.mark.parametrize("env", ["inexistente", "dev"])
def test_refuses_unknown_environment_or_without_promove_de(tmp_path: Path, env: str) -> None:
    result, prs = _run(tmp_path, env)
    assert result.code is ExitCode.CONFIG_ERROR
    assert env in result.lines[0]
    assert prs.calls == []


def test_refuses_frozen_environment(tmp_path: Path) -> None:
    _overlay(tmp_path, "apps-api", "qa", D2)
    result, prs = _run(tmp_path, "homolog", paused=("homolog",))
    assert result.code is ExitCode.BLOCKED_BY_POLICY
    assert "congelado" in result.lines[0]
    assert prs.calls == []


def test_nothing_to_promote_is_a_warning(tmp_path: Path) -> None:
    _overlay(tmp_path, "apps-api", "qa", D2)
    _overlay(tmp_path, "apps-api", "homolog", D2)
    result, prs = _run(tmp_path, "homolog")
    assert result.code is ExitCode.PASS
    assert "nada a promover" in result.lines[0]
    assert prs.calls == []


def test_unknown_target_is_a_config_error(tmp_path: Path) -> None:
    _overlay(tmp_path, "apps-api", "qa", D2)
    result, _ = _run(tmp_path, "homolog", targets=("apps-web",))
    assert result.code is ExitCode.CONFIG_ERROR
    assert "apps-web" in result.lines[0]


def test_opens_the_same_promotion_as_the_chain_with_who_and_why(tmp_path: Path) -> None:
    _overlay(tmp_path, "apps-api", "qa", D2)
    _overlay(tmp_path, "apps-web", "qa", D3)
    _overlay(tmp_path, "apps-web", "homolog", D3)
    origin = Origin("apps-api", "ghcr.io/acme/apps-api", D2, "c" * 40, version="1.2.0")
    (tmp_path / origin_path("apps-api", "qa")).write_text(dump_yaml(origin.to_doc()))
    result, prs = _run(tmp_path, "homolog")
    assert result.code is ExitCode.PASS
    # A versão vai no fim do título; o começo é o que o portal lê.
    assert prs.calls[:2] == [
        "branch hermes/promover-homolog-aaaaaaa",
        "pr hermes: promover homolog (aaaaaaa) · apps-api 1.2.0",
    ]
    assert set(prs.files) == {
        overlay_path("apps-api", "homolog"),
        origin_path("apps-api", "homolog"),
    }
    body = prs.bodies[0]
    assert "@maria" in body
    assert "cliente pediu a correção hoje" in body
    assert "promoção de qa" in body
    assert "1.2.0" in body
    assert "auto-merge" not in prs.calls  # homolog é manual


def test_automatic_destination_keeps_auto_merge(tmp_path: Path) -> None:
    _overlay(tmp_path, "apps-api", "dev", D2)
    result, prs = _run(tmp_path, "qa")
    assert result.code is ExitCode.PASS
    assert "auto-merge" in prs.calls


def test_only_the_requested_targets_are_promoted(tmp_path: Path) -> None:
    _overlay(tmp_path, "apps-api", "qa", D2)
    _overlay(tmp_path, "apps-web", "qa", D3)
    _, prs = _run(tmp_path, "homolog", targets=("apps-web",))
    assert set(prs.files) == {overlay_path("apps-web", "homolog")}


def test_production_destination_opens_the_candidate(tmp_path: Path) -> None:
    _overlay(tmp_path, "apps-api", "homolog", D2)
    _overlay(tmp_path, "apps-api", "prod", D1)
    tagged: list[Candidate] = []

    def tagger(candidate: Candidate) -> list[str]:
        tagged.append(candidate)
        return ["rc.1 gravada"]

    prs = FakePRs()
    result = promote_on_demand(prs, Worktree(tmp_path), CONFIG, _ctx(), "prod", tagger)  # type: ignore[arg-type]
    assert result.code is ExitCode.PASS
    assert any(c.startswith("pr hermes: candidata 1 para prod (aaaaaaa)") for c in prs.calls)
    assert set(prs.files) == {candidate_path(1)}
    assert "@maria" in prs.bodies[0]
    assert result.lines[-1] == "rc.1 gravada"
    assert tagged[0].digests == {"apps-api": ImageRef("ghcr.io/acme/apps-api", D2)}


def test_open_pr_on_the_same_branch_is_updated_not_duplicated(tmp_path: Path) -> None:
    _overlay(tmp_path, "apps-api", "qa", D2)
    branch = "hermes/promover-homolog-aaaaaaa"
    prs = FakePRs([(15, branch), (11, "hermes/promover-homolog-bbbbbbb")])
    result, _ = _run(tmp_path, "homolog", prs)
    assert result.lines[0] == "PR #15 já estava aberto: atualizado (https://example/pr/15)"
    assert prs.calls == [
        f"completa {branch}",
        "update #15 hermes: promover homolog (aaaaaaa)",
        "close #11",
    ]


def test_leftover_branch_without_open_pr_is_redone(tmp_path: Path) -> None:
    _overlay(tmp_path, "apps-api", "qa", D2)
    prs = FakePRs()
    prs.branches.add("hermes/promover-homolog-aaaaaaa")
    _run(tmp_path, "homolog", prs)
    assert prs.calls[:2] == [
        "completa hermes/promover-homolog-aaaaaaa",
        "pr hermes: promover homolog (aaaaaaa)",
    ]


def test_requested_targets_accepts_commas_and_ignores_empty() -> None:
    assert requested_targets(None) == ()
    assert requested_targets([""]) == ()
    assert requested_targets(["apps-api, apps-web", "apps-api"]) == ("apps-api", "apps-web")
