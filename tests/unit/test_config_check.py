import asyncio
from dataclasses import dataclass

from hermes.adapters.containers import RunResult
from hermes.domain.config_check import (
    image_findings,
    missing_base_finding,
    overlays_to_validate,
    targets_without_base,
)
from hermes.services.config_validation import validate_overlays

ROOT = "infra/kubernetes/kustomize"
FILES = [
    f"{ROOT}/api/base/kustomization.yaml",
    f"{ROOT}/api/overlays/dev/kustomization.yaml",
    f"{ROOT}/api/overlays/dev/hermes-origem.yaml",
    f"{ROOT}/api/overlays/prod/kustomization.yaml",
    f"{ROOT}/web/overlays/dev/kustomization.yaml",
    "apps/backend/api/Api.sln",
]


def test_any_change_in_target_infra_validates_all_its_overlays() -> None:
    assert overlays_to_validate([f"{ROOT}/api/base/deployment.yaml"], FILES) == (
        f"{ROOT}/api/overlays/dev",
        f"{ROOT}/api/overlays/prod",
    )
    assert overlays_to_validate(["apps/backend/api/Program.cs"], FILES) == ()
    assert len(overlays_to_validate(FILES, FILES)) == 3


def test_overlay_images_only_by_digest() -> None:
    path = f"{ROOT}/api/overlays/dev/kustomization.yaml"
    ok = {"images": [{"name": "img", "digest": "sha256:" + "a" * 64}]}
    assert image_findings(path, ok) == []
    tagged = {"images": [{"name": "img", "newTag": "1.0"}]}
    bad = {"images": [{"name": "img", "digest": "sha256:xyz"}]}
    assert [f.rule_id for f in image_findings(path, tagged)] == ["CFG011"]
    assert [f.rule_id for f in image_findings(path, bad)] == ["CFG011"]
    assert image_findings(path, None) == []


@dataclass
class FakeRunner:
    bad: str

    async def validate_overlay(self, directory: str) -> RunResult:
        ok = directory != self.bad
        return RunResult(ok, 0 if ok else 1, "" if ok else "invalid: spec.replicas", 0.1)


def test_invalid_overlay_is_cfg010() -> None:
    dirs = [f"{ROOT}/api/overlays/dev", f"{ROOT}/api/overlays/prod"]
    findings = asyncio.run(validate_overlays(FakeRunner(dirs[1]), dirs))  # type: ignore[arg-type]
    assert [(f.rule_id, f.location) for f in findings] == [("CFG010", dirs[1])]
    assert "spec.replicas" in findings[0].message
    assert "exit" not in findings[0].message
    assert f"Rode `kustomize build {dirs[1]}` localmente" in findings[0].fix


def test_deployable_target_needs_a_kustomize_base() -> None:
    assert targets_without_base(["api", "web"], FILES) == ["web"]
    finding = missing_base_finding("web")
    assert finding.rule_id == "CFG012"
    assert not finding.waivable
