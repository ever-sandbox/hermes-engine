from pathlib import Path
from typing import Any

from hermes.adapters.worktree import Worktree
from hermes.domain.promotion import overlay_path
from hermes.domain.rollback import is_promotion_commit, is_rollback_commit, previous_digest
from hermes.services.promote import PromoteHooks, PromoteInput, promote
from hermes.services.smoke import SmokeResult
from tests.unit.test_promotion import CONFIG, D1, D2, TRUSTED, FakePRs

SMOKE_CONFIG = CONFIG.model_copy(
    update={
        "ciclo": CONFIG.ciclo.model_copy(
            update={
                "ambientes": tuple(
                    e.model_copy(update={"smoke": True}) for e in CONFIG.ciclo.ambientes
                )
            }
        )
    }
)


def test_previous_digest() -> None:
    assert previous_digest([D2, D2, None, D1], D2) == D1
    assert previous_digest([D2], D2) is None
    assert is_rollback_commit("hermes: rollback dev (abc1234)")


def _repo_with(tmp_path: Path, env: str) -> Worktree:
    path = tmp_path / overlay_path("apps-api", env)
    path.parent.mkdir(parents=True)
    path.write_text(f"images:\n- name: ghcr.io/acme/x\n  digest: {D2}\n")
    return Worktree(tmp_path)


def _hooks(ok: bool, calls: list[str]) -> PromoteHooks:
    def smoke(env: str, digests: dict[str, Any]) -> list[SmokeResult]:
        calls.append(f"smoke {env}")
        return [SmokeResult(t, ok, "ok" if ok else "health falhou") for t in digests]

    def rollback(env: Any, targets: list[str], reason: str) -> list[str]:
        calls.append(f"rollback {env.name} {targets}")
        return ["PR de rollback #7"]

    return PromoteHooks(smoke, rollback)


def test_smoke_ok_then_next_promotion(tmp_path: Path) -> None:
    calls: list[str] = []
    prs = FakePRs()
    data = PromoteInput(SMOKE_CONFIG, TRUSTED, None, [overlay_path("apps-api", "dev")], "main")
    lines = promote(prs, _repo_with(tmp_path, "dev"), data, _hooks(True, calls))  # type: ignore[arg-type]
    assert calls == ["smoke dev"]
    assert any("homolog" in c for c in prs.calls)
    assert lines[0].startswith("smoke apps-api@dev")


class StaleRollbackPRs(FakePRs):
    def __init__(self) -> None:
        super().__init__()
        self.open = [(95, "hermes/rollback-dev-1b1b2fa")]

    def files_at(self, number: int, branch: str) -> dict[str, str | None]:
        return {overlay_path("apps-api", "dev"): "images: []\n"}

    def delete_closed_branches(self, prefix: str) -> list[str]:
        return []

    def close_open_with_prefix(
        self, prefix: str, keep: int, comment: str, label: Any = None
    ) -> list[int]:
        return [95] if prefix == "hermes/rollback-dev-1b1b2fa" else []


def test_newer_promotion_closes_stale_rollback_of_the_env(tmp_path: Path) -> None:
    prs = StaleRollbackPRs()
    data = PromoteInput(SMOKE_CONFIG, TRUSTED, None, [overlay_path("apps-api", "dev")], "main")
    lines = promote(prs, _repo_with(tmp_path, "dev"), data, _hooks(True, []))  # type: ignore[arg-type]
    assert lines[0] == "PR de rollback #95 fechado (promoção mais nova em dev)"


def test_smoke_failure_opens_rollback_and_stops_chain(tmp_path: Path) -> None:
    calls: list[str] = []
    prs = FakePRs()
    data = PromoteInput(SMOKE_CONFIG, TRUSTED, None, [overlay_path("apps-api", "dev")], "main")
    lines = promote(prs, _repo_with(tmp_path, "dev"), data, _hooks(False, calls))  # type: ignore[arg-type]
    assert calls == ["smoke dev", "rollback dev ['apps-api']"]
    assert prs.calls == []
    assert lines[-1] == "PR de rollback #7"


def test_rollback_merge_suspends_chain(tmp_path: Path) -> None:
    prs = FakePRs()
    data = PromoteInput(
        SMOKE_CONFIG,
        TRUSTED,
        None,
        [overlay_path("apps-api", "dev")],
        "main",
        head_subject="hermes: rollback dev (abc1234) (#9)",
    )
    lines = promote(prs, _repo_with(tmp_path, "dev"), data, _hooks(True, []))  # type: ignore[arg-type]
    assert "suspensa" in lines[0]
    assert prs.calls == []


def test_rollback_merge_rebuilds_open_promotion_of_the_same_env(tmp_path: Path) -> None:
    prs = FakePRs()
    prs.open = [(96, "hermes/promover-dev-1b1b2fa"), (97, "hermes/promover-homolog-1b1b2fa")]
    data = PromoteInput(
        SMOKE_CONFIG,
        TRUSTED,
        None,
        [overlay_path("apps-api", "dev")],
        "main",
        head_subject="hermes: rollback dev (abc1234) (#95)",
    )
    lines = promote(prs, _repo_with(tmp_path, "dev"), data, _hooks(True, []))  # type: ignore[arg-type]
    assert prs.calls == [f"rebase hermes/promover-dev-1b1b2fa {TRUSTED.head_sha[:7]}"]
    assert prs.files == {"overlay-of-96": "conteúdo do build novo"}
    assert lines[1] == "PR #96 refeito sobre a main depois do rollback de dev"


def test_prod_is_smoked_and_cycle_ends(tmp_path: Path) -> None:
    calls: list[str] = []
    data = PromoteInput(SMOKE_CONFIG, TRUSTED, None, [overlay_path("apps-api", "prod")], "main")
    lines = promote(FakePRs(), _repo_with(tmp_path, "prod"), data, _hooks(True, calls))  # type: ignore[arg-type]
    assert calls == ["smoke prod"]
    assert "ciclo concluído" in lines[-1]


def test_smoke_infra_error_neither_rolls_back_nor_promotes(tmp_path: Path) -> None:
    import pytest  # noqa: PLC0415

    from hermes.services.promote import SmokeUnavailableError  # noqa: PLC0415

    def smoke(env: str, digests: dict[str, Any]) -> list[SmokeResult]:
        return [SmokeResult("apps-api", False, "smoke indisponível", infra=True)]

    rolled: list[str] = []
    hooks = PromoteHooks(smoke, lambda env, t, r: rolled.append(r) or [])
    prs = FakePRs()
    data = PromoteInput(SMOKE_CONFIG, TRUSTED, None, [overlay_path("apps-api", "dev")], "main")
    with pytest.raises(SmokeUnavailableError):
        promote(prs, _repo_with(tmp_path, "dev"), data, hooks)  # type: ignore[arg-type]
    assert rolled == []
    assert prs.calls == []


def test_squash_subject_of_single_commit_is_detected() -> None:
    """Regressão: o squash de PR com 1 commit usa a mensagem do commit, não o título."""
    assert is_rollback_commit("chore(hermes): rollback dev (#23)")
    assert is_rollback_commit("hermes: rollback prod (abc1234) (#30)")
    assert not is_rollback_commit("chore(hermes): promover dev")


def test_pr_title_squash_subjects_are_classified() -> None:
    """Com ``PR_TITLE`` o assunto do squash é o título do PR do Hermes mais ``(#N)``."""
    assert is_rollback_commit("hermes: rollback prod (abc1234) (#41)")
    assert is_promotion_commit("hermes: promover hml (abc1234) (#42)")
    assert is_promotion_commit("hermes: promover prod com a candidata 3 (abc1234) (#43)")
    for subject in ("hermes: promover hml (abc1234) (#42)", "hermes: candidata 3 para prod (#44)"):
        assert not is_rollback_commit(subject)
    assert not is_promotion_commit("hermes: candidata 3 para prod (abc1234) (#44)")


def test_digest_history_detects_rollback_even_with_unknown_subject(tmp_path: Path) -> None:
    prs = FakePRs()
    hooks = PromoteHooks(lambda e, d: [], lambda e, t, r: [], was_rolled_back=lambda env: True)
    data = PromoteInput(
        SMOKE_CONFIG,
        TRUSTED,
        None,
        [overlay_path("apps-api", "dev")],
        "main",
        head_subject="qualquer mensagem",
    )
    lines = promote(prs, _repo_with(tmp_path, "dev"), data, hooks)  # type: ignore[arg-type]
    assert "suspensa" in lines[0]
    assert prs.calls == []


def test_promotion_merge_is_never_a_new_build(tmp_path: Path) -> None:
    """Regressão (laço): merge de promoção com imagens no relatório não reabre o 1º ambiente."""
    from hermes.contracts.report import Artifact  # noqa: PLC0415

    report: Any = type(
        "R", (), {"artifacts": (Artifact(target="apps-api", image="ghcr.io/acme/x", digest=D1),)}
    )()
    prs = FakePRs()
    data = PromoteInput(SMOKE_CONFIG, TRUSTED, report, [overlay_path("apps-api", "dev")], "main")
    promote(prs, _repo_with(tmp_path, "dev"), data, _hooks(True, []))  # type: ignore[arg-type]
    assert not any("promover dev" in c for c in prs.calls)


def test_promotion_back_to_an_old_digest_is_not_a_rollback(tmp_path: Path) -> None:
    """Regressão: o cache de conteúdo reaproveitou um digest que dev já tinha usado."""
    from hermes.domain.rollback import is_promotion_commit  # noqa: PLC0415

    assert is_promotion_commit("hermes: promover dev (94e7885) (#119)")
    assert is_promotion_commit("chore(hermes): promover prod com a candidata 3")
    assert not is_promotion_commit("hermes: rollback dev (abc1234) (#9)")
    prs = FakePRs()
    hooks = PromoteHooks(lambda e, d: [], lambda e, t, r: [], was_rolled_back=lambda env: True)
    data = PromoteInput(
        CONFIG,
        TRUSTED,
        None,
        [overlay_path("apps-api", "dev")],
        "main",
        head_subject="hermes: promover dev (94e7885) (#119)",
    )
    lines = promote(prs, _repo_with(tmp_path, "dev"), data, hooks)  # type: ignore[arg-type]
    assert not any("suspensa" in line for line in lines)
    assert any("homolog" in c for c in prs.calls)
