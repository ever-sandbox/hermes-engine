import pytest

from hermes.domain.impact import select_targets
from hermes.domain.plan import build_waves, plan_hash
from hermes.domain.targets import Stack, discover_targets, dotnet_references, owner_of

FILES = [
    "apps/api/Api.csproj",
    "apps/api/Program.cs",
    "apps/web/angular.json",
    "libs/core/Core.csproj",
    "services/batch/pom.xml",
    "apps/web/node_modules/x/angular.json",
    "apps/api/bin/Debug/Api.csproj",
    "README.md",
]


def test_discovery_finds_markers_and_ignores_build_dirs() -> None:
    targets = discover_targets(FILES)
    assert [(t.id, t.stack) for t in targets] == [
        ("apps-api", Stack.DOTNET),
        ("apps-web", Stack.ANGULAR),
        ("libs-core", Stack.DOTNET),
        ("services-batch", Stack.JAVA),
    ]


def test_two_stacks_in_same_dir_is_error() -> None:
    with pytest.raises(ValueError, match="mesmo diretório"):
        discover_targets(["x/pom.xml", "x/angular.json"])


def test_owner_is_deepest_target() -> None:
    targets = discover_targets(["a/A.csproj", "a/b/B.csproj"])
    owner = owner_of("a/b/c.cs", targets)
    assert owner is not None
    assert owner.id == "a-b"


def test_dotnet_references_are_normalized() -> None:
    content = '<ProjectReference Include="..\\..\\libs\\core\\Core.csproj" />'
    assert dotnet_references("apps/api/Api.csproj", content) == ("libs/core/Core.csproj",)


TARGETS = discover_targets(FILES)
GRAPH = {"apps-api": frozenset({"libs-core"}), "libs-core": frozenset()}


def test_change_in_lib_selects_consumers_with_reason() -> None:
    sel = select_targets(["libs/core/X.cs"], TARGETS, GRAPH)
    assert sel.selected == {"libs-core", "apps-api"}
    assert sel.reasons["apps-api"] == ("depende de libs-core",)


def test_inert_change_selects_nothing() -> None:
    assert select_targets(["docs/a.md", "README.md"], TARGETS, GRAPH).selected == set()


def test_unmapped_and_global_select_everything() -> None:
    everyone = {t.id for t in TARGETS}
    assert select_targets(["scripts/x.sh"], TARGETS, GRAPH).selected == everyone
    sel = select_targets(["hermes.yml"], TARGETS, GRAPH)
    assert sel.selected == everyone
    assert "comum a todos os targets" in sel.reasons["apps-web"][0]


def test_waves_follow_dependencies() -> None:
    assert build_waves({"apps-api", "libs-core"}, GRAPH) == (("libs-core",), ("apps-api",))


def test_cycle_is_error() -> None:
    graph = {"a": frozenset({"b"}), "b": frozenset({"a"})}
    with pytest.raises(ValueError, match="ciclo"):
        build_waves({"a", "b"}, graph)


def test_plan_hash_is_deterministic() -> None:
    assert plan_hash({"b": 1, "a": [2]}) == plan_hash({"a": [2], "b": 1})


def test_root_target_does_not_own_promotion_overlays() -> None:
    """Regressão (laço no sandbox-single): overlay em infra/ não reconstrói target na raiz."""
    root = discover_targets(["Service.csproj", "Program.cs"])
    overlay = "infra/kubernetes/kustomize/root/overlays/dev/kustomization.yaml"
    assert select_targets([overlay], root, {}).selected == set()
    assert select_targets(["Program.cs"], root, {}).selected == {"root"}
