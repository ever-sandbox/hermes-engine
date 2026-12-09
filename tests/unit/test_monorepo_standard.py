"""Descoberta e impacto no layout do padrão de monorepo de produto."""

import pytest

from hermes.domain.impact import select_targets
from hermes.domain.targets import Stack, discover_targets, target_id

FILES = [
    "apps/backend/pix-api/pix-api.sln",
    "apps/backend/pix-api/src/Loja.PixApi.Api/Loja.PixApi.Api.csproj",
    "apps/backend/pix-api/tests/Loja.PixApi.UnitTests/Loja.PixApi.UnitTests.csproj",
    "apps/backend/parametrizador/README.md",
    "apps/backend/parametrizador/api/pom.xml",
    "apps/backend/parametrizador/worker/build.gradle.kts",
    "apps/frontend/web-portal/angular.json",
    "apps/frontend/web-portal/package-lock.json",
    "shared/libraries/loja-core/loja-core.sln",
    "shared/libraries/loja-core/src/Loja.Core/Loja.Core.csproj",
    "shared/contracts/eventos.yaml",
    "infra/kubernetes/kustomize/pix-api/overlays/dev/kustomization.yaml",
    "observability/dashboards/pix.json",
]


def test_ids_follow_the_standard() -> None:
    targets = discover_targets(FILES)
    assert [(t.id, t.stack) for t in targets] == [
        ("parametrizador-api", Stack.JAVA),
        ("parametrizador-worker", Stack.JAVA),
        ("pix-api", Stack.DOTNET),
        ("web-portal", Stack.ANGULAR),
        ("loja-core", Stack.DOTNET),
    ]
    pix = next(t for t in targets if t.id == "pix-api")
    assert pix.marker.endswith("pix-api.sln")


def test_target_id_rules() -> None:
    assert target_id("apps/backend/pix-api") == "pix-api"
    assert target_id("apps/backend/parametrizador/api") == "parametrizador-api"
    assert target_id("shared/libraries/loja-core") == "loja-core"
    assert target_id("legado/servico") == "legado-servico"
    assert target_id("") == "root"


def test_duplicate_ids_are_rejected() -> None:
    with pytest.raises(ValueError, match="duplicado 'api'"):
        discover_targets(["apps/backend/api/pom.xml", "apps/services/api/pom.xml"])


TARGETS = discover_targets(FILES)
GRAPH = {"pix-api": frozenset({"loja-core"})}


def test_bounded_context_root_selects_all_subtargets() -> None:
    sel = select_targets(["apps/backend/parametrizador/docker-compose.yml"], TARGETS, GRAPH)
    assert sel.selected == {"parametrizador-api", "parametrizador-worker"}
    assert "comum ao contexto apps/backend/parametrizador" in sel.reasons["parametrizador-api"][0]


def test_subtarget_change_selects_only_it() -> None:
    sel = select_targets(["apps/backend/parametrizador/worker/src/A.kt"], TARGETS, GRAPH)
    assert sel.selected == {"parametrizador-worker"}


def test_shared_library_change_selects_consumers() -> None:
    sel = select_targets(["shared/libraries/loja-core/src/Loja.Core/X.cs"], TARGETS, GRAPH)
    assert sel.selected == {"loja-core", "pix-api"}


def test_infra_and_observability_do_not_rebuild() -> None:
    changed = [FILES[-2], FILES[-1]]
    assert select_targets(changed, TARGETS, GRAPH).selected == set()


def test_shared_contracts_are_conservative() -> None:
    everyone = {t.id for t in TARGETS}
    assert select_targets(["shared/contracts/eventos.yaml"], TARGETS, GRAPH).selected == everyone
