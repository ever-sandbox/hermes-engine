"""Onde cada aviso nasce (ADR 0024): promoção, candidata, produção, smoke, rollback, hotfix."""

from pathlib import Path

from hermes.adapters.worktree import Worktree
from hermes.domain.notifications import ALL_EVENTS, NoticeEvent
from hermes.domain.promotion import overlay_path
from hermes.domain.release import candidate_path
from hermes.services.candidate import ReleaseContext
from hermes.services.hotfix_pr import HotfixInput, open_hotfix
from hermes.services.notifications import merged_notice
from hermes.services.outbox import Outbox
from hermes.services.promote import PromoteInput, promote
from tests.unit import test_hotfix_pr as hotfix
from tests.unit.test_promotion import CONFIG, D2, TRUSTED, FakePRs
from tests.unit.test_release import ReleasePRs, _candidate_repo, _overlay, _write
from tests.unit.test_smoke_rollback import SMOKE_CONFIG, _hooks, _repo_with

E = NoticeEvent


def _events(outbox: Outbox) -> list[tuple[str, str]]:
    return [(n.event, n.title) for n in outbox.notices]


def test_merged_promotion_notifies_promoted_and_the_next_pending_pr(tmp_path: Path) -> None:
    path = overlay_path("apps-api", "dev")
    _write(tmp_path, path, _overlay(D2))
    outbox = Outbox(ALL_EVENTS)
    data = PromoteInput(
        CONFIG, TRUSTED, None, [path], "main", "chore(hermes): promover dev", outbox=outbox
    )
    promote(ReleasePRs([("ana", "APPROVED")]), Worktree(tmp_path), data)  # type: ignore[arg-type]
    assert _events(outbox) == [
        (E.PROMOTED, "Promovido para dev"),
        (E.APPROVAL_PENDING, "Merge pendente: homolog"),
    ]
    done, pending = outbox.notices
    assert dict(done.facts)["Aprovado por"] == "ana"
    assert dict(done.shown_facts())["Versões"].startswith("apps-api 2222")
    assert done.targets == ("apps-api",)
    assert pending.links == (("Abrir PR", "https://example/pr/9"),)
    assert dict(pending.facts)["Quem faz o merge"] == "qualquer pessoa com escrita no repositório"
    assert pending.targets == ("apps-api",)


def test_only_changed_targets_are_notified(tmp_path: Path) -> None:
    """Merge de um target não avisa o squad dos outros targets do mesmo ambiente."""
    path = overlay_path("apps-api", "dev")
    _write(tmp_path, path, _overlay(D2))
    for env in ("dev", "homolog"):
        _write(tmp_path, overlay_path("outro-api", env), _overlay(D2))
    outbox = Outbox(ALL_EVENTS)
    data = PromoteInput(
        CONFIG, TRUSTED, None, [path], "main", "chore(hermes): promover dev", outbox=outbox
    )
    promote(ReleasePRs([("ana", "APPROVED")]), Worktree(tmp_path), data)  # type: ignore[arg-type]
    done, pending = outbox.notices
    assert done.targets == ("apps-api",)
    assert pending.targets == ("apps-api",)


def test_disabled_outbox_records_nothing_and_asks_nothing(tmp_path: Path) -> None:
    path = overlay_path("apps-api", "dev")
    _write(tmp_path, path, _overlay(D2))
    outbox = Outbox()
    data = PromoteInput(
        CONFIG, TRUSTED, None, [path], "main", "chore(hermes): promover dev", outbox=outbox
    )
    promote(FakePRs(), Worktree(tmp_path), data)  # type: ignore[arg-type]  # sem pr_for_commit
    assert outbox.notices == []


def test_candidate_and_production_wait_for_approval(tmp_path: Path) -> None:
    path = overlay_path("apps-api", "homolog")
    _write(tmp_path, path, _overlay(D2))
    outbox = Outbox(frozenset({E.APPROVAL_PENDING}))
    promote(
        ReleasePRs(),
        Worktree(tmp_path),
        PromoteInput(CONFIG, TRUSTED, None, [path], "main", outbox=outbox),
    )  # type: ignore[arg-type]
    (candidate,) = outbox.notices
    assert candidate.title == "Aprovação pendente: prod"
    assert candidate.targets == ("apps-api",)
    assert dict(candidate.facts)["Quem aprova"] == "ana"
    assert "Aceite" in candidate.text
    _candidate_repo(tmp_path)
    outbox = Outbox(ALL_EVENTS)
    data = PromoteInput(CONFIG, TRUSTED, None, [candidate_path(1)], "main", outbox=outbox)
    promote(ReleasePRs([("ana", "APPROVED")]), Worktree(tmp_path), data)  # type: ignore[arg-type]
    (prod,) = outbox.notices
    assert prod.event == E.APPROVAL_PENDING
    assert "aceite por ana" in prod.text


def test_automatic_environment_is_not_pending(tmp_path: Path) -> None:
    from hermes.contracts.report import Artifact  # noqa: PLC0415
    from tests.unit.test_promotion import D1  # noqa: PLC0415

    run = type("Run", (), {"sha": "c" * 40, "url": "https://ci/run/1"})()
    artifact = Artifact(target="apps-api", image="ghcr.io/acme/x", digest=D1)
    report = type("R", (), {"artifacts": (artifact,), "run": run})()
    outbox = Outbox(ALL_EVENTS)
    data = PromoteInput(CONFIG, TRUSTED, report, [], "main", outbox=outbox)  # type: ignore[arg-type]
    promote(FakePRs(), Worktree(tmp_path), data)  # type: ignore[arg-type]
    assert outbox.notices == []


def test_smoke_failure_is_a_failure_notice(tmp_path: Path) -> None:
    outbox = Outbox(ALL_EVENTS)
    path = overlay_path("apps-api", "dev")
    data = PromoteInput(SMOKE_CONFIG, TRUSTED, None, [path], "main", outbox=outbox)
    promote(FakePRs(), _repo_with(tmp_path, "dev"), data, _hooks(False, []))  # type: ignore[arg-type]
    (notice,) = outbox.notices
    assert (notice.event, notice.title) == (E.FAILURE, "Falha: smoke em dev")
    assert dict(notice.facts)["Detalhe"] == "smoke falhou em dev"
    assert notice.targets == ("apps-api",)


def test_rollback_merge_is_a_rollback_notice(tmp_path: Path) -> None:
    outbox = Outbox(ALL_EVENTS)
    data = PromoteInput(
        SMOKE_CONFIG,
        TRUSTED,
        None,
        [overlay_path("apps-api", "dev")],
        "main",
        head_subject="hermes: rollback dev (abc1234) (#9)",
        outbox=outbox,
    )
    promote(FakePRs(), _repo_with(tmp_path, "dev"), data, _hooks(True, []))  # type: ignore[arg-type]
    assert _events(outbox) == [(E.ROLLBACK, "Rollback executado: dev")]
    assert outbox.notices[0].targets == ("apps-api",)


def test_hotfix_opened_and_merged(tmp_path: Path) -> None:
    hotfix._overlay(tmp_path, "apps-api", "prod", hotfix.D1)
    outbox = Outbox(ALL_EVENTS)
    ctx = ReleaseContext(hotfix.SHA, "main", outbox=outbox)
    data = HotfixInput(hotfix.CONFIG, hotfix._report(hotfix.API), ctx)
    open_hotfix(hotfix.FakePRs(), Worktree(tmp_path), data)  # type: ignore[arg-type]
    (opened,) = outbox.notices
    assert opened.title == "Hotfix 2 aguardando aprovação"
    assert dict(opened.facts)["Incidente"] == "INC-123"
    assert opened.links == (("Abrir PR", "https://example/pr/50"),)
    assert opened.targets == ("apps-api",)
    outbox.notices.clear()
    merged_notice(FakePRs(), Worktree(tmp_path), outbox, "prod", (hotfix.SHA, True, {"apps-api"}))  # type: ignore[arg-type]
    assert _events(outbox) == [(E.HOTFIX, "Hotfix em prod")]
