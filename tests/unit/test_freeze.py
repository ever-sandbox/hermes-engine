"""ENV001: ambiente congelado (``ciclo.entrega.pausar`` da base) barra o PR."""

from collections.abc import Mapping, Sequence
from dataclasses import replace

from hermes.adapters.yaml_loader import dump_yaml
from hermes.domain.freeze import PrIdentity, freeze_findings
from hermes.domain.promotion import origin_path, overlay_path
from hermes.domain.release import acceptance_path, candidate_path
from hermes.services.freeze import FreezeCheck, frozen_environment_findings, paused_in
from tests.unit.test_promotion import CONFIG

PROMOTION = PrIdentity(7, "hermes: promover prod (abc1234)", "hermes/promover-prod-abc1234")
ROLLBACK = PrIdentity(8, "hermes: rollback prod (abc1234)", "hermes/rollback-prod-abc1234")


def _hermes_yml(paused: Sequence[str]) -> str:
    data = CONFIG.model_dump(mode="json", by_alias=True, exclude_none=True)
    data["ciclo"]["entrega"] = {"pausar": list(paused)}
    return dump_yaml(data)


def _check(
    changed: Sequence[str],
    paused: Sequence[str] = ("prod",),
    pr: PrIdentity = PROMOTION,
    files: Mapping[str, str] | None = None,
) -> FreezeCheck:
    base = {"hermes.yml": _hermes_yml(paused), **(files or {})}
    return FreezeCheck(pr, changed, base.get, (files or {}).get)


def _rules(check: FreezeCheck) -> list[str]:
    return [f.rule_id for f in frozen_environment_findings(check)]


def test_domain_blocks_each_frozen_environment_once() -> None:
    touched = [("a/prod/k.yaml", "prod"), ("b/prod/k.yaml", "prod"), ("c/dev/k.yaml", "dev")]
    findings = freeze_findings(touched, {"prod"})
    assert [(f.rule_id, f.location) for f in findings] == [("ENV001", "a/prod/k.yaml")]
    only = findings[0]
    assert only.message.startswith("prod está congelado em ciclo.entrega.pausar")
    assert "descongele num PR próprio antes" in only.message
    assert (only.severity.value, only.finding_class.value, only.waivable) == (
        "block",
        "policy",
        False,
    )


def test_domain_lets_the_proven_rollback_through() -> None:
    assert freeze_findings([("x", "prod")], {"prod"}, rollback=True) == []
    assert len(freeze_findings([("x", "prod")], {"prod"})) == 1


def test_title_and_branch_together_are_what_names_a_rollback() -> None:
    assert ROLLBACK.is_hermes_rollback
    assert not PrIdentity(9, "hermes: rollback prod", "feat/qualquer").is_hermes_rollback
    assert not PrIdentity(9, "fix: volta", "hermes/rollback-prod-abc1234").is_hermes_rollback


def test_overlay_of_frozen_environment_is_blocked() -> None:
    changed = [overlay_path("apps-api", "prod"), origin_path("apps-api", "prod")]
    assert _rules(_check(changed)) == ["ENV001"]
    assert _rules(_check([overlay_path("apps-api", "homolog")])) == []


def test_governance_comes_from_the_base() -> None:
    """Descongelar no próprio PR não libera; congelar no próprio PR não barra."""
    unfreeze_here = _check(["hermes.yml", overlay_path("apps-api", "prod")])
    assert _rules(unfreeze_here) == ["ENV001"]
    freeze_here = _check([overlay_path("apps-api", "prod")], paused=())
    assert _rules(freeze_here) == []


def test_candidate_and_acceptance_use_the_candidate_target() -> None:
    manifest = dump_yaml({"numero": 3, "de": "homolog", "para": "prod"})
    new_candidate = _check([candidate_path(3)], files={candidate_path(3): manifest})
    assert _rules(new_candidate) == ["ENV001"]
    acceptance = _check(
        [acceptance_path(3), overlay_path("apps-api", "prod")],
        files={candidate_path(3): manifest, acceptance_path(3): "numero: 3\n"},
    )
    assert _rules(acceptance) == ["ENV001"]
    to_homolog = dump_yaml({"numero": 4, "de": "dev", "para": "homolog"})
    assert _rules(_check([candidate_path(4)], files={candidate_path(4): to_homolog})) == []


def test_rollback_pr_of_frozen_environment_needs_the_proof() -> None:
    check = _check([overlay_path("apps-api", "prod")], pr=ROLLBACK)
    assert _rules(check) == ["ENV001"]
    assert _rules(replace(check, rollback=lambda: True)) == []


def test_without_valid_base_config_nothing_is_frozen() -> None:
    assert paused_in({}.get) == ()
    assert paused_in({"hermes.yml": "version: [\n"}.get) == ()
    assert paused_in({"hermes.yml": _hermes_yml(["homolog", "prod"])}.get) == ("homolog", "prod")
