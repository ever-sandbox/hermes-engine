"""Saída em anéis (ADR 0036): dias úteis, anéis, versões e troca do pin do engine."""

from datetime import date

import pytest
from pydantic import ValidationError

from hermes.adapters.yaml_loader import parse_contract
from hermes.contracts.common import StrictModel
from hermes.contracts.rollout import HermesRollout
from hermes.domain.engine_pin import caller_refs, config_ref_replaced, retarget_caller
from hermes.domain.rings import (
    BumpStatus,
    RingSchedule,
    add_business_days,
    bump_branch,
    decide,
    latest_stable,
    oldest,
    revert_branch,
    version_key,
)
from hermes.services.bump_texts import parse_marker, plan_line

TUESDAY = date(2026, 12, 1)
FRIDAY = date(2026, 12, 4)
SATURDAY = date(2026, 12, 5)


@pytest.mark.parametrize(
    ("start", "days", "expected"),
    [
        (TUESDAY, 0, TUESDAY),
        (TUESDAY, 3, FRIDAY),
        (FRIDAY, 1, date(2026, 12, 7)),  # pula sábado e domingo
        (SATURDAY, 0, SATURDAY),  # anel 0: o próprio dia, mesmo no fim de semana
        (SATURDAY, 1, date(2026, 12, 7)),
        (TUESDAY, 8, date(2026, 12, 11)),
    ],
)
def test_business_days_are_monday_to_friday(start: date, days: int, expected: date) -> None:
    assert add_business_days(start, days) == expected


def test_each_ring_waits_after_the_previous_one() -> None:
    schedule = RingSchedule({"sandbox": 0, "loja": 1})
    assert schedule.ring_of("Sandbox") == 0
    assert schedule.ring_of("outro") == 2
    assert schedule.opens(0, TUESDAY) == TUESDAY
    assert schedule.opens(1, TUESDAY) == FRIDAY  # +3
    assert schedule.opens(2, TUESDAY) == date(2026, 12, 11)  # +3 +5
    sparse = RingSchedule({}, default=3, waits={2: 1})
    assert sparse.opens(3, TUESDAY) == date(2026, 12, 2)  # anéis 1 e 3 não esperam


@pytest.mark.parametrize(
    ("current", "today", "status"),
    [
        ("hermes/v0.40.0", date(2026, 12, 3), BumpStatus.WAITING),
        ("hermes/v0.40.0", FRIDAY, BumpStatus.DUE),
        ("hermes/v0.41.0", FRIDAY, BumpStatus.CURRENT),
        ("hermes/v0.42.0", FRIDAY, BumpStatus.AHEAD),
        ("hermes/v0.41.0-rc.2", FRIDAY, BumpStatus.DUE),
        (None, FRIDAY, BumpStatus.UNKNOWN),
    ],
)
def test_decide(current: str | None, today: date, status: BumpStatus) -> None:
    schedule = RingSchedule({"loja": 1})
    row = decide("loja", current, "hermes/v0.41.0", (schedule, TUESDAY, today))
    assert (row.ring, row.opens, row.status) == (1, FRIDAY, status)


def test_versions_order_rc_before_stable() -> None:
    assert version_key("hermes/v1.2.3") == (1, 2, 3, 1, 0)
    assert version_key("hermes/v1.2.3-rc.4") == (1, 2, 3, 0, 4)
    assert version_key("v1.2.3") is None
    tags = ["hermes/v0.9.0", "hermes/v0.10.0", "hermes/v0.11.0-rc.1", "outra"]
    assert latest_stable(tags) == "hermes/v0.10.0"
    assert latest_stable(["hermes/v1.0.0-rc.1"]) is None
    assert oldest(["hermes/v0.10.0", "hermes/v0.9.1", "x"]) == "hermes/v0.9.1"
    assert bump_branch("hermes/v0.41.0") == "hermes/bump-0.41.0"
    assert revert_branch("hermes/v0.41.0") == "hermes/reverter-bump-0.41.0"


CONFIG = """version: 2
produto: loja
engine:   # versão do engine
  # comentário fica
  ref: "hermes/v0.40.0"   # fixa
outro:
  ref: hermes/v0.1.0
"""


def test_config_ref_keeps_the_rest_of_the_file() -> None:
    replaced = config_ref_replaced(CONFIG, "hermes/v0.41.0")
    assert replaced == CONFIG.replace('"hermes/v0.40.0"', '"hermes/v0.41.0"')
    inline = "version: 2\nengine: {ref: hermes/v0.40.0}\n"
    assert (
        config_ref_replaced(inline, "hermes/v1.0.0") == "version: 2\nengine: {ref: hermes/v1.0.0}\n"
    )
    assert (
        config_ref_replaced("version: 2\noutro:\n  ref: hermes/v0.1.0\n", "hermes/v1.0.0") is None
    )


CALLER = """jobs:
  hermes:
    uses: acme/hermes-engine/.github/workflows/ci.yml@hermes/v0.40.0
    with:
      engine-ref: hermes/v0.40.0
  outro:
    uses: actions/checkout@0123456789012345678901234567890123456789 # v6.0.0
"""


def test_caller_swaps_only_the_engine_references() -> None:
    assert caller_refs(CALLER, "acme/hermes-engine") == ["hermes/v0.40.0", "hermes/v0.40.0"]
    swapped = retarget_caller(CALLER, "ACME/hermes-engine", "hermes/v0.41.0")
    assert swapped == CALLER.replace("hermes/v0.40.0", "hermes/v0.41.0")
    other = "jobs:\n  x:\n    uses: outra/engine/.github/workflows/ci.yml@hermes/v0.1.0\n"
    assert retarget_caller(other, "acme/hermes-engine", "hermes/v9.9.9") == other
    assert caller_refs(other, "acme/hermes-engine") == []


ORG = """hermes:
  aneis:
    0: [sandbox, Hermes-Docs]
    1: [loja]
  anel_padrao: 3
  espera_dias_uteis: {1: 2, 2: 5, 3: 1}
  automerge: true
"""


class Wrapper(StrictModel):
    hermes: HermesRollout


def test_rollout_contract_reads_rings_from_yaml() -> None:
    rollout = parse_contract(ORG, "hermes-org.yml", Wrapper).hermes
    schedule = rollout.schedule()
    assert schedule.ring_of("hermes-docs") == 0
    assert schedule.ring_of("x") == 3
    assert schedule.opens(3, TUESDAY) == add_business_days(TUESDAY, 8)
    assert rollout.automerge
    assert not rollout.segurar
    assert HermesRollout().schedule().opens(2, TUESDAY) == date(2026, 12, 11)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"aneis": {0: ["a"], 1: ["A"]}}, "anéis 0 e 1"),
        ({"espera_dias_uteis": {0: 1}}, "anel 0 não espera"),
        ({"aneis": {10: ["a"]}}, "less than or equal"),
        ({"anel": 1}, "Extra inputs"),
    ],
)
def test_rollout_contract_rejects(data: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        HermesRollout.model_validate(data)


def test_plan_line_and_marker() -> None:
    row = decide("loja", "hermes/v0.40.0", "hermes/v0.41.0", (RingSchedule(), TUESDAY, TUESDAY))
    assert "anel 2  hermes/v0.40.0 → hermes/v0.41.0  aguardando: o anel 2 recebe em 11/12/2026" in (
        plan_line(row)
    )
    same = decide("loja", "hermes/v0.41.0", "hermes/v0.41.0", (RingSchedule(), TUESDAY, TUESDAY))
    assert plan_line(same).endswith("anel 2  hermes/v0.41.0  em dia")
    body = "x\n<!-- hermes-bump de=hermes/v0.40.0 para=hermes/v0.41.0 -->\n"
    assert parse_marker(body) == ("hermes/v0.40.0", "hermes/v0.41.0")
    assert parse_marker("sem marcador") is None
