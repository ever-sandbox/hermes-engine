"""Quebra-vidro (ADR 0036): quando um commit é bypass, a issue de pós-mortem e o aviso."""

from datetime import UTC, datetime

from hermes.domain.break_glass import (
    LABEL,
    Entry,
    bypass_actor,
    bypass_reason,
    issue_body,
    issue_title,
    marker,
)
from hermes.domain.notifications import ALL_EVENTS, NoticeEvent
from hermes.services.break_glass import AuditInput, PushedCommit, audit
from hermes.services.outbox import Outbox
from tests.unit.fake_hub import REPO, FakeHub

SHA = "a" * 40
AT = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)


def _entry(pr: int | None = 7, state: str | None = "success") -> Entry:
    return Entry(SHA, "fix: corrige o checkout", pr, state, "ana")


def test_green_pr_head_is_the_normal_path() -> None:
    assert bypass_reason(_entry()) is None


def test_push_without_pr_is_break_glass() -> None:
    assert bypass_reason(_entry(pr=None, state=None)) == (
        "entrou sem PR (push direto na branch padrão)"
    )


def test_red_pending_or_missing_check_is_break_glass() -> None:
    for state, word in (("failure", "failure"), ("pending", "pending"), (None, "ausente")):
        assert f"Hermes CI {word}" in (bypass_reason(_entry(state=state)) or "")


def test_title_has_the_short_sha_and_the_subject() -> None:
    assert issue_title(_entry()) == "quebra-vidro: aaaaaaa fix: corrige o checkout"
    long = Entry(SHA, "x" * 200, None, None, "ana")
    assert len(issue_title(long)) <= len("quebra-vidro: aaaaaaa ") + 80


def test_body_has_marker_deadlines_and_the_postmortem_questions() -> None:
    body = issue_body(_entry(state="failure"), AT, "https://example/run/1")
    assert body.startswith(marker(SHA))
    assert "Voltar ao normal até 2026-12-08 14:00 UTC" in body
    assert "Pós-mortem preenchido até 2026-12-10 10:00 UTC" in body
    for question in ("O que aconteceu?", "Por que o Hermes não serviu?", "O que foi feito?"):
        assert f"### {question}" in body
    assert "@ana" in body
    assert "https://example/run/1" in body


def test_bypass_actor_is_the_team_always() -> None:
    assert bypass_actor(42) == {"actor_id": 42, "actor_type": "Team", "bypass_mode": "always"}


def _hub(state: str | None, merged: bool = True) -> FakeHub:
    hub = FakeHub()
    pr = hub.add_pull("feat/x", merged_by={"login": "bia"}, merge_commit_sha=SHA)
    pr["head"]["sha"] = "h"
    if merged:
        hub.commit_pulls[SHA] = [pr]  # type: ignore[attr-defined]
    if state:
        hub.states["h"] = state  # type: ignore[attr-defined]
    return hub


def _audit(hub: FakeHub, outbox: Outbox | None = None) -> list[str]:
    data = AuditInput([PushedCommit(SHA, "fix: x")], "carla", AT, None)
    return [a.url for a in audit(hub, REPO, data, outbox or Outbox(ALL_EVENTS))]


def test_merge_with_green_pr_opens_nothing() -> None:
    hub = _hub("success")
    assert _audit(hub) == []
    assert hub.issues == []  # type: ignore[attr-defined]


def test_merge_with_red_pr_opens_one_issue_for_the_merger() -> None:
    hub = _hub("failure")
    outbox = Outbox(ALL_EVENTS)
    assert _audit(hub, outbox) == ["https://example/issues/1"]
    (issue,) = hub.issues  # type: ignore[attr-defined]
    assert issue["title"] == "quebra-vidro: aaaaaaa fix: x"
    assert issue["labels"] == [LABEL]
    assert issue["assignees"] == ["bia"]
    assert LABEL in hub.labels  # type: ignore[attr-defined]
    (notice,) = outbox.notices
    assert notice.event == NoticeEvent.BREAK_GLASS
    assert ("Pós-mortem", "https://example/issues/1") in notice.links


def test_second_run_finds_the_issue_and_opens_no_other() -> None:
    hub = _hub(None)
    first = _audit(hub)
    outbox = Outbox(ALL_EVENTS)
    assert _audit(hub, outbox) == first
    assert len(hub.issues) == 1  # type: ignore[attr-defined]
    assert outbox.notices == []


def test_direct_push_goes_to_the_pusher() -> None:
    hub = _hub("success", merged=False)
    _audit(hub)
    (issue,) = hub.issues  # type: ignore[attr-defined]
    assert issue["assignees"] == ["carla"]
    assert "push direto" in issue["body"]


def test_person_who_cannot_be_assigned_still_gets_the_issue() -> None:
    hub = _hub("failure")
    hub.commit_pulls[SHA][0]["merged_by"] = {"login": "estranho"}  # type: ignore[attr-defined]
    assert _audit(hub) == ["https://example/issues/1"]
    assert "assignees" not in hub.issues[0]  # type: ignore[attr-defined]


def test_bot_is_never_assigned() -> None:
    hub = _hub("failure")
    hub.commit_pulls[SHA][0]["merged_by"] = {"login": "app[bot]"}  # type: ignore[attr-defined]
    _audit(hub)
    assert hub.issues[0]["assignees"] == []  # type: ignore[attr-defined]


def test_notice_is_not_registered_when_the_event_is_off() -> None:
    outbox = Outbox(frozenset({NoticeEvent.FAILURE}))
    _audit(_hub("failure"), outbox)
    assert outbox.notices == []
