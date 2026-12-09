"""Imagem de migração por target no job de build (ADR 0037): build no PR, publicação no push."""

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from pydantic import ValidationError

from hermes.adapters.containers import RunResult
from hermes.contracts.database_config import DatabaseConfig, RepoDatabaseConfig
from hermes.contracts.report import Artifact, HermesReport, ImageKind
from hermes.domain.database import (
    DatabasePolicy,
    DbMode,
    MigrationBuild,
    TargetDbPrefs,
    migration_builds,
    resolve_database,
)
from hermes.domain.database_rules import missing_base_image
from hermes.domain.findings import Severity
from hermes.domain.levels import Enforcement, Gate
from hermes.domain.overlay_images import ImageRef
from hermes.domain.signature import SignerIdentity
from hermes.domain.status import CheckStatus
from hermes.services.execute import ExecOptions
from hermes.services.overlays import built_refs
from hermes.services.signature import SignatureJob, run_signature
from tests.unit.test_image_build import DIGEST, SHA, FakeRunner, _go, _repo

BASE = "ghcr.io/acme/hermes-liquibase:0.42.0"
CHANGELOG = "infra/database/liquibase/api/changelog-master.xml"
BUILD = MigrationBuild("api", CHANGELOG, BASE)
MIGRATION_DIGEST = "sha256:" + "e" * 64


@dataclass
class DbRunner(FakeRunner):
    migrations: list[tuple[str, str, tuple[str, str] | None]] = field(default_factory=list)
    pushed: list[str] = field(default_factory=list)
    broken: bool = False

    async def build_migration(
        self, build: MigrationBuild, version: str, auth: tuple[str, str] | None = None
    ) -> RunResult:
        self.migrations.append((build.target, version, auth))
        if self.broken:
            return RunResult(False, 1, "pull access denied for hermes-liquibase", 0.1)
        return RunResult(True, 0, "", 0.1)

    async def publish_migration(
        self, build: MigrationBuild, version: str, address: str, auth: tuple[str, str]
    ) -> RunResult:
        self.pushed.append(address)
        found = await self.build_migration(build, version, auth)
        if not found.ok:
            return found
        return RunResult(True, 0, f"{address.split(':', 1)[0]}@{MIGRATION_DIGEST}", 0.1)


def _opts(**extra: object) -> ExecOptions:
    return ExecOptions(
        product="loja",
        head_sha=SHA,
        registry="ghcr.io/acme",
        repo="acme/loja",
        token="t",
        migrations={"api": BUILD},
        versions={"api": "1.4.0"},
        **extra,  # type: ignore[arg-type]
    )


def test_dockerfile_and_env_carry_changelog_and_version() -> None:
    text = BUILD.dockerfile("1.4.0")
    assert text.startswith(f"FROM {BASE}\n")
    assert f"HERMES_BANCO_CHANGELOG={CHANGELOG}" in text
    assert "HERMES_VERSAO=1.4.0" in text
    assert text.endswith(
        "COPY infra/database/liquibase/api/ /workspace/infra/database/liquibase/api/\n"
    )
    assert BUILD.env("1.4.1") != BUILD.env("1.4.0")  # outra versão, outro build


def test_pr_builds_the_migration_image_without_pushing(tmp_path: Path) -> None:
    runner = DbRunner()
    artifacts, _, judged = _go(runner, _repo(tmp_path), _opts())
    assert artifacts == []
    assert runner.pushed == []
    # A base está no registry da org: a credencial vai só para baixá-la.
    assert runner.migrations == [("api", "1.4.0", ("hermes", "t"))]
    assert [(g.target, g.status) for g, _ in judged] == [
        ("api", CheckStatus.PASSED),
        ("web", CheckStatus.PASSED),
        ("api-banco", CheckStatus.PASSED),  # linha própria: "Imagem de migração · api"
    ]


def test_base_outside_the_org_registry_gets_no_credential(tmp_path: Path) -> None:
    runner = DbRunner()
    other = MigrationBuild("api", CHANGELOG, "mirror.local/hermes-liquibase:0.42.0")
    opts = ExecOptions(
        product="loja",
        head_sha=SHA,
        registry="ghcr.io/acme",
        repo="acme/loja",
        token="t",
        migrations={"api": other},
    )
    _go(runner, _repo(tmp_path), opts)
    assert runner.migrations == [("api", f"sha-{SHA[:12]}", None)]  # sem versão: o commit


def test_broken_migration_build_is_bld001_with_a_dockerfile_to_reproduce(tmp_path: Path) -> None:
    runner = DbRunner(broken=True)
    _, _, judged = _go(runner, _repo(tmp_path), _opts())
    gate, finding = judged[-1]
    assert (gate.gate, gate.target, gate.status) == (Gate.BUILD, "api-banco", CheckStatus.FAILED)
    assert finding is not None
    assert finding.location == "api"  # o achado continua no target
    assert (finding.rule_id, finding.severity, finding.waivable) == (
        "BLD001",
        Severity.BLOCK,
        False,
    )
    assert "api-banco" in finding.message
    assert f"FROM {BASE}" in finding.fix


def test_push_publishes_the_migration_next_to_the_app(tmp_path: Path) -> None:
    runner = DbRunner()
    artifacts, _, judged = _go(runner, _repo(tmp_path), _opts(publish=True))
    assert judged == []
    assert runner.pushed == [f"ghcr.io/acme/loja/api-banco:sha-{SHA[:12]}"]
    kinds = [(a.target, a.image, a.kind) for a in artifacts]
    assert kinds == [
        ("api", "ghcr.io/acme/loja/api", ImageKind.APP),
        ("api", "ghcr.io/acme/loja/api-banco", ImageKind.MIGRATION),
        ("web", "ghcr.io/acme/loja/web", ImageKind.APP),
    ]
    migration = artifacts[1]
    assert (migration.digest, migration.version) == (MIGRATION_DIGEST, "1.4.0")
    assert built_refs(artifacts) == {
        "api": ImageRef(
            "ghcr.io/acme/loja/api", DIGEST, ("ghcr.io/acme/loja/api-banco", MIGRATION_DIGEST)
        ),
        "web": ImageRef("ghcr.io/acme/loja/web", DIGEST),
    }


def test_failed_migration_push_stops_before_promoting(tmp_path: Path) -> None:
    runner = DbRunner(broken=True)
    artifacts, _, judged = _go(runner, _repo(tmp_path), _opts(publish=True))
    assert [a.kind for a in artifacts] == [ImageKind.APP]  # a do api, antes da falha
    ((gate, finding),) = judged
    assert gate.status is CheckStatus.FAILED
    assert finding is not None and finding.rule_id == "BLD001"
    assert built_refs(artifacts)["api"].migration is None


def test_migration_of_a_reused_target_is_signed_not_only_verified() -> None:
    runner = DbRunner()
    app = Artifact(target="api", image="ghcr.io/acme/api", digest=DIGEST, content_hash="h")
    banco = app.model_copy(update={"image": "ghcr.io/acme/api-banco", "kind": ImageKind.MIGRATION})
    calls: list[str] = []

    async def cosign(args, ref, access):  # type: ignore[no-untyped-def]
        calls.append(f"{args[0]} {ref.split('@')[0]}")
        return RunResult(True, 0, "", 0)

    runner.cosign = cosign  # type: ignore[method-assign]
    job = SignatureJob(
        SignerIdentity("acme/hermes-engine", "acme/loja"),
        access=None,  # type: ignore[arg-type]
        enforcement=Enforcement.BLOCK,
        artifacts=(app, banco),
        reused=frozenset({"api"}),
    )
    kept, _ = asyncio.run(run_signature(runner, job))  # type: ignore[arg-type]
    assert sorted(calls) == ["sign ghcr.io/acme/api-banco", "verify ghcr.io/acme/api"]
    assert all(a.signed for a in kept)


def test_old_reports_without_kind_read_as_app() -> None:
    doc = {"target": "api", "image": "ghcr.io/acme/api", "digest": DIGEST}
    assert Artifact.model_validate(doc).kind is ImageKind.APP
    assert "kind" in HermesReport.model_json_schema()["$defs"]["Artifact"]["properties"]


POLICY = DatabasePolicy(base_image=BASE)
FILES = (CHANGELOG, "infra/database/liquibase/web/changelog-master.xml", "apps/x/README.md")


def test_builds_only_for_deployable_targets_with_the_folder() -> None:
    builds, missing = migration_builds(POLICY, FILES, {}, {"api", "outro"})
    assert (builds, missing) == ({"api": BUILD}, ())


def test_mode_off_and_custom_changelog() -> None:
    prefs = {
        "api": TargetDbPrefs(changelog="infra/database/liquibase/api/mestre.yaml"),
        "web": TargetDbPrefs(mode=DbMode.OFF),
    }
    builds, _ = migration_builds(POLICY, FILES, prefs, {"api", "web"})
    assert builds == {
        "api": MigrationBuild("api", "infra/database/liquibase/api/mestre.yaml", BASE)
    }


def test_base_image_is_accepted_in_the_org_and_in_the_repo_and_the_repo_wins() -> None:
    org = DatabaseConfig(imagem_base=BASE)
    repo = RepoDatabaseConfig(
        imagem_base="mirror.local:5000/hermes/hermes-liquibase@sha256:" + "a" * 64
    )
    assert resolve_database(org.prefs()).base_image == BASE
    assert resolve_database(org.prefs(), repo.prefs()).base_image == repo.imagem_base
    assert resolve_database(org.prefs(), RepoDatabaseConfig().prefs()).base_image == BASE
    with pytest.raises(ValidationError):
        DatabaseConfig(imagem_base="não é imagem")


def test_without_base_image_nothing_is_built_and_db006_warns() -> None:
    builds, missing = migration_builds(DatabasePolicy(), FILES, {}, {"api", "web"})
    assert (builds, missing) == ({}, ("api", "web"))
    (finding,) = missing_base_image(missing)
    assert (finding.rule_id, finding.severity) == ("DB006", Severity.WARN)
    assert finding.message == (
        "`api`, `web` têm migrações mas não têm imagem de migração: as migrações não vão rodar."
    )
    assert "imagem_base" in finding.fix
    assert missing_base_image(()) == []
    (one,) = missing_base_image(("root",))
    assert one.message.startswith("`root` tem migrações mas não tem imagem de migração")
