from hermes.domain.branding import BODY_LIMIT, Brand, cell, document
from hermes.domain.promotion import EnvSpec
from hermes.services.pr_texts import ImageRow, promotion_body, rollback_body

BRAND = Brand("ACME Varejo", "https://example.test/icon.png", "https://docs.test", "v9.9.9")
D = "sha256:" + "a" * 64


def test_promotion_body_has_identity_images_and_gate() -> None:
    env = EnvSpec("prod", "homolog", False, True, (), False, ())
    body = promotion_body(
        BRAND, env, "candidata 3", "b" * 40, [ImageRow("loja-api", "x", D, "1.2.0")]
    )
    assert body.startswith('<h3><img src="https://example.test/icon.png"')
    assert "Hermes · Promoção para prod" in body
    assert "<b>ACME Varejo</b>" in body
    assert "> [!IMPORTANT]" in body
    assert "| `loja-api` | 1.2.0 | `aaaaaaaaaaaa` |" in body
    assert f"x@{D}" in body
    assert "Hermes v9.9.9 · ACME Varejo" in body
    assert '<a href="https://docs.test">documentação</a>' in body


def test_rollback_body_lists_files_and_reason() -> None:
    env = EnvSpec("dev", None, True, False, (), True, ())
    body = rollback_body(BRAND, env, "smoke falhou | health", {"a.yaml": "x", "b.yaml": None})
    assert "> [!WARNING]" in body
    assert "smoke falhou \\| health" in body
    assert "removido" in body


def test_document_without_brand_and_size_limit() -> None:
    text = document(Brand(), "Teste", ["x" * (BODY_LIMIT + 10)])
    assert len(text) <= BODY_LIMIT
    assert "<img" not in text
    assert cell("a |\n b") == "a \\| b"
