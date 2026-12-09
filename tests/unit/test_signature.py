import asyncio
import itertools
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from hermes.adapters.containers import ContainerRunner, CosignAccess, RunResult
from hermes.contracts.report import Artifact
from hermes.domain.findings import Severity
from hermes.domain.levels import Enforcement, Gate
from hermes.domain.signature import OIDC_ISSUER, SignerIdentity, sign_args, verify_args
from hermes.domain.status import CheckStatus
from hermes.services.signature import SignatureJob, promoted_refs, run_signature

IDENTITY = SignerIdentity("acme/hermes-engine", "acme/loja")
DIGEST = "sha256:" + "a" * 64
ART = Artifact(target="loja-api", image="ghcr.io/acme/loja-loja-api", digest=DIGEST)


@dataclass
class FakeRunner:
    ok: bool = True
    calls: list[tuple[str, ...]] = field(default_factory=list)

    async def cosign(self, args: Sequence[str], ref: str, access: CosignAccess) -> RunResult:
        self.calls.append(tuple(args))
        return RunResult(self.ok, 0 if self.ok else 1, "" if self.ok else "no signatures", 0.1)


def _run(runner: FakeRunner, job: SignatureJob) -> tuple[list[Artifact], list]:  # type: ignore[type-arg]
    return asyncio.run(run_signature(runner, job))  # type: ignore[arg-type]


def test_identity_only_accepts_engine_workflow_on_release_tag() -> None:
    pattern = re.compile(IDENTITY.identity_regexp())
    ok = "https://github.com/acme/hermes-engine/.github/workflows/ci.yml@refs/tags/hermes/v1.2.0"
    assert pattern.match(ok)
    branch = "https://github.com/acme/hermes-engine/.github/workflows/ci.yml@refs/heads/main"
    other = "https://github.com/acme/loja/.github/workflows/ci.yml@refs/tags/hermes/v1.2.0"
    assert not pattern.match(branch)
    assert not pattern.match(other)
    tag = "https://github.com/acme/hermes-engine/.github/workflows/ci.yml@refs/tags/"
    assert pattern.match(tag + "hermes/v1.2.0-rc.1")
    for bad in (
        "hermes/v1.2.0x",
        "hermes/vmain",
        "hermes/v1.2.0/x",
        "hermes/v1.2",
        "hermes/v1.2.0-",
    ):
        assert not pattern.match(tag + bad), bad


def test_cosign_args() -> None:
    ref = f"{ART.image}@{DIGEST}"
    assert sign_args(ref, IDENTITY) == ("sign", "--yes", "-a", "hermes.repo=acme/loja", ref)
    verify = verify_args(ref, IDENTITY)
    assert verify[0] == "verify"
    assert verify[-1] == ref
    assert OIDC_ISSUER in verify
    assert "acme/loja" in verify
    flags = dict(itertools.pairwise(verify))
    assert flags["--certificate-github-workflow-ref"] == "refs/heads/main"
    assert flags["--certificate-github-workflow-trigger"] == "push"
    other = verify_args(ref, SignerIdentity("acme/hermes-engine", "acme/loja", "trunk"))
    assert "refs/heads/trunk" in other


def test_line_signature_is_only_tried_for_the_digest_of_the_record() -> None:
    ref = f"{ART.image}@{DIGEST}"
    tried: list[str] = []

    class Runner(FakeRunner):
        async def cosign(self, args: Sequence[str], ref: str, access: CosignAccess) -> RunResult:
            flags = dict(itertools.pairwise(args))
            tried.append(flags["--certificate-github-workflow-ref"])
            return RunResult(tried[-1].endswith("release/api/1.2"), 0, "", 0.1)

    for lines, expected in (
        ({DIGEST: "release/api/1.2"}, CheckStatus.PASSED),
        ({"sha256:" + "b" * 64: "release/api/1.2"}, CheckStatus.FAILED),
        ({}, CheckStatus.FAILED),
    ):
        job = SignatureJob(
            IDENTITY, CosignAccess(), Enforcement.BLOCK, verify=(("a", ref),), lines=lines
        )
        _, judged = _run(Runner(), job)
        assert judged[0][0].status is expected
    assert tried == ["refs/heads/main", "refs/heads/release/api/1.2"] + ["refs/heads/main"] * 2


def test_promoted_refs_reads_changed_overlays_only() -> None:
    overlay = "infra/kubernetes/kustomize/loja-api/overlays/dev/kustomization.yaml"
    files = {overlay: f"images:\n- name: ghcr.io/acme/loja-loja-api\n  digest: {DIGEST}\n"}
    refs = promoted_refs(
        [overlay, "apps/x.cs", "infra/kubernetes/kustomize/a/base/k.yaml"], files.get
    )
    assert refs == [("loja-api", f"ghcr.io/acme/loja-loja-api@{DIGEST}")]


def test_promoted_refs_follow_new_name() -> None:
    """Overlay de antes da v0.44 (ADR 0039): a imagem que roda é a do ``newName``."""
    overlay = "infra/kubernetes/kustomize/loja-api/overlays/dev/kustomization.yaml"
    text = (
        "images:\n- name: ghcr.io/acme/loja-api\n  newName: ghcr.io/acme/loja/loja-api\n"
        f"  digest: {DIGEST}\n"
    )
    refs = promoted_refs([overlay], {overlay: text}.get)
    assert refs == [("loja-api", f"ghcr.io/acme/loja/loja-api@{DIGEST}")]


def test_off_does_nothing_and_no_work_is_skipped() -> None:
    runner = FakeRunner()
    kept, judged = _run(runner, SignatureJob(IDENTITY, CosignAccess(), Enforcement.OFF, (ART,)))
    assert (kept, judged, runner.calls) == ([ART], [], [])
    _, judged = _run(runner, SignatureJob(IDENTITY, CosignAccess(), Enforcement.BLOCK))
    assert judged[0][0].status is CheckStatus.SKIPPED_NOT_APPLICABLE


def test_signed_artifact_is_marked() -> None:
    kept, judged = _run(
        FakeRunner(), SignatureJob(IDENTITY, CosignAccess(), Enforcement.BLOCK, (ART,))
    )
    assert kept[0].signed
    assert judged[0][0].gate is Gate.SIGNATURE
    assert judged[0][0].status is CheckStatus.PASSED


def test_unsigned_artifact_is_dropped_when_blocking_and_kept_when_observing() -> None:
    block = SignatureJob(IDENTITY, CosignAccess(), Enforcement.BLOCK, (ART,))
    kept, judged = _run(FakeRunner(ok=False), block)
    finding = judged[0][1]
    assert kept == []
    assert finding is not None
    assert (finding.rule_id, finding.severity) == ("SIG001", Severity.BLOCK)
    assert "id-token" in finding.fix
    observe = SignatureJob(IDENTITY, CosignAccess(), Enforcement.OBSERVE, (ART,))
    kept, judged = _run(FakeRunner(ok=False), observe)
    assert kept[0].signed is False
    assert judged[0][1] is not None
    assert judged[0][1].severity is Severity.INFO


def test_promotion_with_unsigned_digest_is_blocked() -> None:
    ref = f"{ART.image}@{DIGEST}"
    job = SignatureJob(IDENTITY, CosignAccess(), Enforcement.BLOCK, verify=(("loja-api", ref),))
    runner = FakeRunner(ok=False)
    _, judged = _run(runner, job)
    assert runner.calls[0][0] == "verify"
    finding = judged[0][1]
    assert finding is not None
    assert finding.rule_id == "SIG002"
    assert finding.severity is Severity.BLOCK


def test_fake_runner_matches_adapter_signature() -> None:
    assert hasattr(ContainerRunner, "cosign")


def test_credential_only_goes_to_the_org_registry() -> None:
    seen: list[CosignAccess] = []

    class Runner(FakeRunner):
        async def cosign(self, args: Sequence[str], ref: str, access: CosignAccess) -> RunResult:
            seen.append(access)
            return RunResult(True, 0, "", 0)

    access = CosignAccess(auth=("x", "segredo"))
    for image in ("ghcr.io/acme/api", "ghcr.io/acme-evil/api", "evil.example/api"):
        job = SignatureJob(
            IDENTITY,
            access,
            Enforcement.BLOCK,
            verify=(("api", f"{image}@{DIGEST}"),),
            registry="ghcr.io/acme",
        )
        _run(Runner(), job)
    assert seen == [access, CosignAccess(), CosignAccess()]
