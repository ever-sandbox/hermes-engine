from hermes.domain.content_hash import (
    cache_tag,
    closure,
    content_hash,
    in_root_target,
    in_target_content,
)


def test_closure_follows_internal_dependencies() -> None:
    graph = {"api": frozenset({"core"}), "core": frozenset({"util"}), "util": frozenset()}
    assert closure("api", graph) == {"api", "core", "util"}
    assert closure("util", graph) == {"util"}


def test_hash_depends_only_on_paths_and_blobs() -> None:
    a = content_hash([("x/a.cs", "1"), ("x/b.cs", "2")])
    assert a == content_hash([("x/b.cs", "2"), ("x/a.cs", "1")])
    assert a != content_hash([("x/a.cs", "1"), ("x/b.cs", "3")])
    assert cache_tag(a) == "hash-" + a.removeprefix("sha256:")[:40]


def test_root_target_ignores_hermes_configuration() -> None:
    assert in_root_target("Program.cs")
    assert not in_root_target("hermes.yml")
    assert not in_root_target("docs/index.md")
    assert not in_root_target("mkdocs.yml")
    assert not in_root_target("catalog-info.yaml")
    assert not in_root_target(".github/workflows/hermes.yml")
    assert not in_root_target("infra/kubernetes/kustomize/root/overlays/dev/kustomization.yaml")


def test_target_in_subfolder_ignores_its_documentation() -> None:
    roots = ("apps/api", "libs/core")
    assert in_target_content("apps/api/Program.cs", roots)
    assert not in_target_content("apps/api/docs/index.md", roots)
    assert not in_target_content("apps/api/mkdocs.yml", roots)
    assert not in_target_content("libs/core/catalog-info.yaml", roots)
    assert not in_target_content("libs/core/docs/adr/0001.md", roots)


def test_only_top_level_documentation_of_the_target_is_ignored() -> None:
    roots = ("apps/api",)
    assert in_target_content("apps/api/src/docs/Guide.cs", roots)
    assert in_target_content("apps/api/src/mkdocs.yml", roots)
    assert in_target_content("apps/api-docs/index.md", ("apps/api-docs",))
    assert in_target_content("apps/apidocs/x.md", roots)


def test_deepest_folder_decides_for_nested_targets() -> None:
    roots = ("apps/api", "apps/api/plugin")
    assert not in_target_content("apps/api/plugin/docs/index.md", roots)
    assert in_target_content("apps/api/plugin/Plugin.cs", roots)
