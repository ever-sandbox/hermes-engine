"""Imagem da aplicação e imagem de migração no mesmo overlay (ADR 0037)."""

from dataclasses import replace

from hermes.domain.hotfix import HotfixRecord, HotfixTarget
from hermes.domain.overlay_images import (
    ImageRef,
    images_of,
    is_app_image,
    is_migration_image,
    migration_image,
    released_digests,
)
from hermes.domain.promotion import Origin, image_keys, with_image_digest, with_images
from hermes.domain.release import Candidate, differing_digests
from tests.unit.test_hotfix import record as hotfix_record

APP = "ghcr.io/acme/loja-api"
BANCO = "ghcr.io/acme/loja-api-banco"
D1, D2, D3, D4 = (f"sha256:{c * 64}" for c in "1234")


def _overlay(*images: tuple[str, str]) -> dict[str, object]:
    return {
        "apiVersion": "kustomize.config.k8s.io/v1beta1",
        "kind": "Kustomization",
        "resources": ["../../base"],
        "images": [{"name": n, "digest": d} for n, d in images],
    }


def test_names_tell_the_app_from_the_migration() -> None:
    assert migration_image(APP) == BANCO
    assert is_migration_image(BANCO, "loja-api")
    assert not is_migration_image(APP, "loja-api")
    assert is_app_image(APP, "loja-api")
    assert is_app_image("ghcr.io/acme/loja-loja-api", "loja-api")  # nome antigo, até a v0.19
    assert not is_app_image(BANCO, "loja-api")


def test_images_of_returns_the_app_even_when_the_migration_comes_last() -> None:
    doc = _overlay((APP, D1), (BANCO, D2))
    assert images_of(doc, "loja-api") == ImageRef(APP, D1, (BANCO, D2))
    reversed_doc = _overlay((BANCO, D2), (APP, D1))
    assert images_of(reversed_doc, "loja-api") == ImageRef(APP, D1, (BANCO, D2))


def test_images_of_without_migration_or_app() -> None:
    assert images_of(_overlay((APP, D1)), "loja-api") == ImageRef(APP, D1)
    assert images_of(_overlay((BANCO, D2)), "loja-api") is None
    assert images_of(None, "loja-api") is None
    assert images_of({"images": [{"name": APP}]}, "loja-api") is None


def test_writing_the_migration_keeps_the_app_and_vice_versa() -> None:
    doc = _overlay((APP, D1), (BANCO, D2))
    moved = with_image_digest(doc, BANCO, D4, "loja-api")
    assert moved["images"] == [{"name": APP, "digest": D1}, {"name": BANCO, "digest": D4}]
    moved = with_image_digest(doc, APP, D3, "loja-api")
    assert moved["images"] == [{"name": APP, "digest": D3}, {"name": BANCO, "digest": D2}]


def test_legacy_app_name_is_kept_as_base_name_but_never_the_migration() -> None:
    old = "ghcr.io/acme/loja-loja-api"
    doc = _overlay((old, D1), (BANCO, D2))
    moved = with_image_digest(doc, APP, D3, "loja-api")
    assert moved["images"] == [
        {"name": BANCO, "digest": D2},
        {"name": old, "newName": APP, "digest": D3},
    ]


def test_migration_in_another_registry_is_replaced_under_the_base_name() -> None:
    other = "registry.local/acme/loja-api-banco"
    doc = _overlay((APP, D1), (other, D2))
    moved = with_images(doc, ImageRef(APP, D3, (BANCO, D4)), "loja-api")
    assert moved["images"] == [
        {"name": APP, "digest": D3},
        {"name": other, "newName": BANCO, "digest": D4},
    ]


def test_overlay_before_v044_gets_the_repo_image_under_the_old_name() -> None:
    """ADR 0039: a base ainda diz <registry>/<target>; a imagem nova vai em newName."""
    new_app, new_banco = "ghcr.io/acme/loja/loja-api", "ghcr.io/acme/loja/loja-api-banco"
    doc = _overlay((APP, D1), (BANCO, D2))
    moved = with_images(doc, ImageRef(new_app, D3, (new_banco, D4)), "loja-api")
    assert moved["images"] == [
        {"name": APP, "newName": new_app, "digest": D3},
        {"name": BANCO, "newName": new_banco, "digest": D4},
    ]
    assert images_of(moved, "loja-api") == ImageRef(new_app, D3, (new_banco, D4))
    again = with_images(moved, ImageRef(new_app, D1, (new_banco, D2)), "loja-api")
    assert [i["name"] for i in again["images"]] == [APP, BANCO]  # segue o nome da base


def test_rollback_to_an_image_of_the_old_name_drops_new_name() -> None:
    new_app = "ghcr.io/acme/loja/loja-api"
    doc = {"images": [{"name": APP, "newName": new_app, "digest": D3}]}
    moved = with_image_digest(doc, APP, D1, "loja-api")
    assert moved["images"] == [{"name": APP, "digest": D1}]


def test_new_overlay_takes_the_base_name_from_another_overlay() -> None:
    new_app, new_banco = "ghcr.io/acme/loja/loja-api", "ghcr.io/acme/loja/loja-api-banco"
    sibling = {"images": [{"name": APP, "newName": new_app, "digest": D1}, {"name": BANCO}]}
    keys = image_keys([None, sibling], "loja-api")
    assert keys == (APP, BANCO)
    moved = with_images(None, ImageRef(new_app, D3, (new_banco, D4)), "loja-api", keys)
    assert moved["images"] == [
        {"name": APP, "newName": new_app, "digest": D3},
        {"name": BANCO, "newName": new_banco, "digest": D4},
    ]
    fresh = with_images(None, ImageRef(new_app, D3), "loja-api", image_keys([], "loja-api"))
    assert fresh["images"] == [{"name": new_app, "digest": D3}]


def test_with_images_adds_the_missing_migration_entry() -> None:
    """Primeiro build com banco: o overlay só tem o componente, sem entrada em images."""
    moved = with_images(_overlay((APP, D1)), ImageRef(APP, D3, (BANCO, D4)), "loja-api")
    assert moved["images"] == [{"name": APP, "digest": D3}, {"name": BANCO, "digest": D4}]


def test_without_migration_the_existing_one_is_kept() -> None:
    moved = with_images(_overlay((APP, D1), (BANCO, D2)), ImageRef(APP, D3), "loja-api")
    assert moved["images"] == [{"name": APP, "digest": D3}, {"name": BANCO, "digest": D2}]


def test_a_new_migration_alone_is_a_difference_to_promote() -> None:
    source = {"loja-api": ImageRef(APP, D1, (BANCO, D3))}
    target = {"loja-api": ImageRef(APP, D1, (BANCO, D2))}
    assert differing_digests(source, target) == source
    assert differing_digests(source, source) == {}


def test_released_digests_cover_both_images() -> None:
    assert released_digests(ImageRef(APP, D1, (BANCO, D2))) == (D1, D2)
    assert released_digests(ImageRef(APP, D1)) == (D1,)


def test_origin_records_the_migration_and_reads_old_files() -> None:
    origin = Origin("loja-api", APP, D1, "c" * 40, migration=(BANCO, D2))
    doc = origin.to_doc()
    assert doc["banco"] == {"imagem": BANCO, "digest": D2}
    assert Origin.from_doc(doc) == origin
    old = Origin("loja-api", APP, D1, "c" * 40)
    assert "banco" not in old.to_doc()
    assert Origin.from_doc(old.to_doc()).migration is None


def test_candidate_manifest_carries_the_migration() -> None:
    cand = Candidate(3, "homolog", "prod", "c" * 40, {"loja-api": ImageRef(APP, D1, (BANCO, D2))})
    doc = cand.to_doc()
    assert doc["alvos"]["loja-api"]["banco"] == {"imagem": BANCO, "digest": D2}
    assert Candidate.from_doc(doc) == cand
    plain = Candidate(3, "homolog", "prod", "c" * 40, {"loja-api": ImageRef(APP, D1)})
    assert "banco" not in plain.to_doc()["alvos"]["loja-api"]


def test_hotfix_record_carries_the_migration() -> None:
    target = HotfixTarget(APP, D1, "1.2.3", (BANCO, D2))
    record = replace(hotfix_record(), targets={"loja-api": target})
    back = HotfixRecord.from_doc(record.to_doc())
    assert back.digests == {"loja-api": ImageRef(APP, D1, (BANCO, D2))}


def test_unpinned_migration_in_the_prod_render_explains_where_the_digest_comes_from() -> None:
    from hermes.domain.rendered import image_finding  # noqa: PLC0415

    found = image_finding("overlays/prod", BANCO, "ghcr.io/acme")
    assert found is not None and found.rule_id == "CFG011"
    assert "migração" in found.fix
    app = image_finding("overlays/prod", APP, "ghcr.io/acme")
    assert app is not None and "migração" not in app.fix
    assert image_finding("overlays/prod", f"{BANCO}@{D1}", "ghcr.io/acme") is None


def test_component_render_without_the_marker_warns_and_with_it_does_not() -> None:
    from hermes.domain.rendered import migration_marker_finding  # noqa: PLC0415

    job = {"kind": "Job", "metadata": {"name": "api-banco", "labels": {"hermes/banco": "pre"}}}
    marker = {"kind": "PodTemplate", "metadata": {"labels": {"hermes/banco": "versao"}}}
    app = {"kind": "Deployment", "metadata": {"name": "api"}}
    found = migration_marker_finding("overlays/prod", [app, job])
    assert found is not None and found.rule_id == "DB007" and "Synced" in found.message
    assert migration_marker_finding("overlays/prod", [app, job, marker]) is None
    assert migration_marker_finding("overlays/prod", [app]) is None  # sem banco, nada a dizer


def test_engine_component_carries_the_tracked_marker_with_the_migration_image() -> None:
    """O componente do engine traz o PodTemplate que muda com o digest de migração (ADR 0037)."""
    from pathlib import Path  # noqa: PLC0415

    from hermes.adapters.yaml_loader import load_yaml  # noqa: PLC0415

    folder = Path(__file__).parents[2] / "components" / "liquibase"
    kustomization = load_yaml((folder / "kustomization.yaml").read_text(), "kustomization")
    assert "versao.yaml" in kustomization["resources"]
    marker = load_yaml((folder / "versao.yaml").read_text(), "versao.yaml")
    assert marker["kind"] == "PodTemplate"
    assert marker["template"]["spec"]["containers"][0]["image"] == "hermes-banco"
    selected = [
        (t["select"].get("kind"), path)
        for r in kustomization["replacements"]
        for t in r["targets"]
        for path in t["fieldPaths"]
    ]
    assert ("PodTemplate", "template.spec.containers.[name=liquibase].image") in selected
    assert ("PodTemplate", "metadata.name") in selected
