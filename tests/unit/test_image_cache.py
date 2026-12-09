"""Cache por conteúdo: a main só reaproveita imagem que ela comprovadamente construiu (ADR 0029)."""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from hermes.adapters.containers import CosignAccess, RunResult
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import dump_yaml
from hermes.contracts.report import Artifact, HermesReport
from hermes.domain.levels import Enforcement
from hermes.domain.promotion import Origin, origin_path, overlay_path, with_image_digest
from hermes.domain.signature import ImageBinding, SignerIdentity, sign_args, verify_args
from hermes.domain.status import CheckStatus
from hermes.domain.targets import Stack, Target
from hermes.services.execute import ExecOptions, _images
from hermes.services.image_cache import recorded_digests
from hermes.services.promotion_pr import report_origins
from hermes.services.signature import SignatureJob, run_signature
from hermes.services.signing import sign_report

API = Target("apps/loja/api", Stack.DOTNET, "apps/loja/api/Api.csproj")
HASH = "sha256:" + "d" * 64
IMAGE = "ghcr.io/acme/loja/api"
TAG = f"{IMAGE}:hash-{'d' * 40}"
PLANTED, GOOD, BUILT = ("sha256:" + c * 64 for c in "123")
IDENTITY = SignerIdentity("acme/hermes-engine", "acme/loja")


@dataclass
class Registry:
    """Registry falso: etiquetas, digests existentes e o que a main assinou com vínculo."""

    tags: dict[str, str] = field(default_factory=dict)
    existing: set[str] = field(default_factory=set)
    signed: set[tuple[str, str, str]] = field(default_factory=set)
    log: str = "no matching signatures"
    built: list[str] = field(default_factory=list)
    cosigned: list[tuple[str, ...]] = field(default_factory=list)

    async def crane(self, args: Sequence[str], ref: str, auth: object) -> RunResult:
        if args[0] != "digest":
            return RunResult(True, 0, "", 0)
        name = args[1]
        digest = name.split("@")[1] if "@" in name else self.tags.get(name, "")
        if not digest or ("@" in name and digest not in self.existing):
            return RunResult(False, 1, "MANIFEST_UNKNOWN", 0)
        return RunResult(True, 0, digest, 0)

    async def cosign(self, args: Sequence[str], ref: str, access: CosignAccess) -> RunResult:
        self.cosigned.append(tuple(args))
        notes = dict(a.split("=", 1) for a in args if a.startswith("hermes."))
        key = (ref, notes.get("hermes.target", ""), notes.get("hermes.hash", ""))
        ok = args[0] == "sign" or key in self.signed
        return RunResult(ok, 0 if ok else 1, "" if ok else self.log, 0)

    async def publish_image(self, dockerfile: str, address: str, *_: str) -> RunResult:
        self.built.append(address)
        return RunResult(True, 0, f"{IMAGE}@{BUILT}", 0)


def _opts(enforcement: Enforcement, **extra: object) -> ExecOptions:
    values: dict[str, object] = {
        "signature": enforcement,
        "signer": IDENTITY,
        "hashes": {"api": HASH},
        **extra,
    }
    return ExecOptions(
        "loja",
        "a" * 40,
        "ghcr.io/acme",
        True,
        repo="acme/loja",
        token="t",
        **values,  # type: ignore[arg-type]
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "apps/loja/api").mkdir(parents=True)
    (tmp_path / API.dockerfile).write_text("FROM scratch\n")
    return tmp_path


def _go(runner: Registry, root: Path, opts: ExecOptions):  # type: ignore[no-untyped-def]
    return asyncio.run(_images(runner, root, [API], opts))  # type: ignore[arg-type]


@pytest.mark.parametrize("enforcement", list(Enforcement))
def test_planted_tag_is_never_reused(root: Path, enforcement: Enforcement) -> None:
    runner = Registry(tags={TAG: PLANTED}, existing={PLANTED})
    (artifact,), reused, judged = _go(runner, root, _opts(enforcement))
    assert (artifact.digest, reused, runner.built) == (BUILT, frozenset(), [TAG])
    rules = [f.rule_id for _, f in judged if f is not None]
    assert rules == ([] if enforcement is Enforcement.OFF else ["CAC001"])


def test_image_signed_by_main_for_the_same_target_and_hash_is_reused(root: Path) -> None:
    runner = Registry(tags={TAG: GOOD}, signed={(f"{IMAGE}@{GOOD}", "api", HASH)})
    (artifact,), reused, _ = _go(runner, root, _opts(Enforcement.BLOCK))
    assert (artifact.digest, reused, runner.built) == (GOOD, frozenset({"api"}), [])
    assert artifact.content_hash == HASH
    (args,) = runner.cosigned
    assert args == verify_args(f"{IMAGE}@{GOOD}", IDENTITY, binding=ImageBinding("api", HASH))
    assert "refs/heads/main" in args


@pytest.mark.parametrize(
    ("target", "content"), [("web", HASH), ("api", "sha256:" + "e" * 64), ("", "")]
)
def test_signature_of_another_target_or_content_or_without_the_binding_is_not_proof(
    root: Path, target: str, content: str
) -> None:
    runner = Registry(tags={TAG: GOOD}, signed={(f"{IMAGE}@{GOOD}", target, content)})
    (artifact,), reused, _ = _go(runner, root, _opts(Enforcement.BLOCK))
    assert (artifact.digest, reused) == (BUILT, frozenset())


def test_signed_image_recorded_in_git_survives_an_overwritten_tag(root: Path) -> None:
    """Build não determinístico: sem isto, sobrescrever a etiqueta geraria promoção nova."""
    runner = Registry(tags={TAG: PLANTED}, signed={(f"{IMAGE}@{GOOD}", "api", HASH)})
    (artifact,), reused, _ = _go(runner, root, _opts(Enforcement.BLOCK, recorded={"api": (GOOD,)}))
    assert (artifact.digest, reused, runner.built) == (GOOD, frozenset({"api"}), [])


def test_git_record_alone_proves_only_without_a_blocking_signature(root: Path) -> None:
    for enforcement in Enforcement:
        runner = Registry(existing={GOOD})
        opts = _opts(enforcement, recorded={"api": (GOOD,)})
        (artifact,), _, _ = _go(runner, root, opts)
        strict = enforcement is Enforcement.BLOCK
        assert artifact.digest == (BUILT if strict else GOOD), enforcement


def test_recorded_digest_gone_from_the_registry_is_rebuilt(root: Path) -> None:
    (artifact,), _, _ = _go(Registry(), root, _opts(Enforcement.OFF, recorded={"api": (GOOD,)}))
    assert artifact.digest == BUILT


def test_registry_or_network_down_is_infrastructure_not_a_rebuild(root: Path) -> None:
    runner = Registry(tags={TAG: GOOD}, log="dial tcp: i/o timeout")
    artifacts, _, judged = _go(runner, root, _opts(Enforcement.BLOCK))
    assert (artifacts, runner.built) == ([], [])
    assert [f.rule_id for _, f in judged if f is not None] == ["INF001"]


def test_unknown_signer_never_proves(root: Path) -> None:
    runner = Registry(tags={TAG: GOOD}, signed={(f"{IMAGE}@{GOOD}", "api", HASH)})
    (artifact,), _, _ = _go(runner, root, _opts(Enforcement.BLOCK, signer=None))
    assert artifact.digest == BUILT


def test_rebuild_with_the_same_digest_says_nothing(root: Path) -> None:
    runner = Registry(tags={TAG: BUILT})
    _, _, judged = _go(runner, root, _opts(Enforcement.BLOCK))
    assert judged == []


# ------------------------------------------------------------------ registro no git


def _environment(root: Path, env: str, origin: Origin, digest: str | None = None) -> None:
    files = {
        overlay_path("api", env): dump_yaml(
            with_image_digest(None, IMAGE, digest or origin.digest)
        ),
        origin_path("api", env): dump_yaml(origin.to_doc()),
    }
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)


def _origin(**extra: object) -> Origin:
    values: dict[str, object] = {"content_hash": HASH, "digest": GOOD, "target": "api", **extra}
    return Origin(image=IMAGE, commit="a" * 40, **values)  # type: ignore[arg-type]


def test_record_counts_only_whole(root: Path) -> None:
    tree, hashes = Worktree(root), {"api": HASH}
    _environment(root, "dev", _origin())
    assert recorded_digests(tree, hashes) == {"api": (GOOD,)}
    assert recorded_digests(tree, {"api": "sha256:" + "e" * 64}) == {}
    _environment(root, "dev", _origin(content_hash=None))  # imagem antiga, sem o vínculo
    assert recorded_digests(tree, hashes) == {}
    _environment(root, "dev", _origin(target="web"))
    assert recorded_digests(tree, hashes) == {}
    _environment(root, "dev", _origin(), digest=PLANTED)
    assert recorded_digests(tree, hashes) == {}
    (root / origin_path("api", "dev")).write_text("a: [")
    assert recorded_digests(tree, hashes) == {}


def test_dev_comes_first_to_avoid_a_useless_promotion(root: Path) -> None:
    _environment(root, "alfa", _origin(digest=PLANTED))
    _environment(root, "dev", _origin())
    assert recorded_digests(Worktree(root), {"api": HASH}) == {"api": (GOOD, PLANTED)}


def test_origin_round_trip() -> None:
    assert Origin.from_doc(_origin().to_doc()).content_hash == HASH
    assert "hash_conteudo" not in _origin(content_hash=None).to_doc()


# ----------------------------------------------------------------------- assinatura


def _artifact(content: str | None = HASH) -> Artifact:
    return Artifact(target="api", image=IMAGE, digest=GOOD, content_hash=content)


def _sign(runner: Registry, job: SignatureJob) -> tuple[list[Artifact], list]:  # type: ignore[type-arg]
    return asyncio.run(run_signature(runner, job))  # type: ignore[arg-type]


def test_signature_carries_the_binding() -> None:
    runner, ref = Registry(), f"{IMAGE}@{GOOD}"
    job = SignatureJob(IDENTITY, CosignAccess(), Enforcement.BLOCK, (_artifact(),))
    _sign(runner, job)
    (args,) = runner.cosigned
    assert args == sign_args(ref, IDENTITY, ImageBinding("api", HASH))
    assert f"hermes.hash={HASH}" in args
    line = SignatureJob(IDENTITY, CosignAccess(), Enforcement.BLOCK, (_artifact(None),))
    _sign(runner, line)
    assert not any("hermes.hash" in a for a in runner.cosigned[1])


@pytest.mark.parametrize("enforcement", [Enforcement.OBSERVE, Enforcement.WARN, Enforcement.BLOCK])
def test_reused_image_is_never_signed_again(enforcement: Enforcement) -> None:
    runner = Registry()
    reused = frozenset({"api"})
    job = SignatureJob(IDENTITY, CosignAccess(), enforcement, (_artifact(),), reused=reused)
    kept, ((gate, finding),) = _sign(runner, job)
    assert [c[0] for c in runner.cosigned] == ["verify"]
    assert gate.status is CheckStatus.FAILED
    assert finding is not None
    assert (finding.rule_id, "nunca é assinada de novo" in finding.fix) == ("SIG001", True)
    assert [a.signed for a in kept] == ([] if enforcement is Enforcement.BLOCK else [False])


def test_reused_image_without_content_hash_is_refused() -> None:
    runner = Registry(signed={(f"{IMAGE}@{GOOD}", "", "")})
    reused = frozenset({"api"})
    job = SignatureJob(
        IDENTITY, CosignAccess(), Enforcement.BLOCK, (_artifact(None),), reused=reused
    )
    kept, ((gate, _),) = _sign(runner, job)
    assert (kept, gate.status, runner.cosigned) == ([], CheckStatus.FAILED, [])


def test_origin_of_the_promotion_records_the_content_hash() -> None:
    run = SimpleNamespace(sha="a" * 40, url=None)
    report: Any = SimpleNamespace(artifacts=(_artifact(),), run=run)
    assert report_origins(report, {"api": 1})["api"].content_hash == HASH


def test_reused_image_with_proof_stays_signed() -> None:
    runner = Registry(signed={(f"{IMAGE}@{GOOD}", "api", HASH)})
    job = SignatureJob(
        IDENTITY, CosignAccess(), Enforcement.BLOCK, (_artifact(),), reused=frozenset({"api"})
    )
    (kept,), _ = _sign(runner, job)
    assert kept.signed
    assert [c[0] for c in runner.cosigned] == ["verify"]


def test_the_signing_job_takes_reused_targets_from_the_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[SignatureJob] = []

    async def run(_root: Path, job: SignatureJob) -> tuple[list[Artifact], list[object]]:
        seen.append(job)
        return list(job.artifacts), []

    monkeypatch.setattr("hermes.services.signing._run", run)
    target = {
        "id": "api",
        "path": "apps/loja/api",
        "stack": "dotnet",
        "selected": True,
        "reasons": [],
    }
    web = {**target, "id": "web", "path": "apps/loja/web"}
    report = HermesReport.model_validate(
        {
            "schema": "hermes-report/v1",
            "engine": {"version": "1", "ref": "hermes/v1.0.0"},
            "run": {
                "repo": "acme/loja",
                "sha": "a" * 40,
                "event": "push",
                "started_at": "2026-12-03T00:00:00Z",
                "finished_at": "2026-12-03T00:00:00Z",
            },
            "verdict": "passed",
            "exit_code": 0,
            "plan": {
                "hash": "x",
                "targets": [{**target, "cache": "reused"}, {**web, "cache": "executed"}],
                "waves": [],
            },
            "gates": [],
            "artifacts": [_artifact().model_dump()],
            "security": {"level": "silver", "mode": "block"},
        }
    )
    sign_report(Path(), report, IDENTITY, CosignAccess())
    assert seen[0].reused == frozenset({"api"})
