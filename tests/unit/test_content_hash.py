from hermes.domain.content_hash import cache_tag, closure, content_hash, in_root_target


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
