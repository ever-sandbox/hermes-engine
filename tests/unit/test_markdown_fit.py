from hermes.domain.branding import BODY_LIMIT, Brand, details, document
from hermes.domain.markdown_fit import fit_blocks, split_blocks

BRAND = Brand("ACME", None, None, "v1", "https://ci.test/run/1")


def _log(n: int) -> str:
    return details("Trecho do log", "```text\n" + "linha\n\n" * n + "```")


def test_split_keeps_details_and_code_whole() -> None:
    text = "# título\n\n" + _log(3) + "\n\nfim\n\n```\na\n\nb\n```"
    blocks = split_blocks(text)
    assert blocks[0] == "# título"
    assert blocks[1].startswith("<details>") and blocks[1].endswith("</details>")
    assert blocks[2] == "fim"
    assert blocks[3] == "```\na\n\nb\n```"


def test_fit_drops_folded_first_from_the_end() -> None:
    blocks = ["a" * 10, _log(1), "b" * 10, _log(1)]
    kept, dropped = fit_blocks(blocks, 60)
    assert kept == ["a" * 10, "b" * 10]
    assert dropped == 2


def test_fit_drops_tail_blocks_after_folded() -> None:
    kept, dropped = fit_blocks(["a" * 10, "b" * 10, "c" * 10], 22)
    assert kept == ["a" * 10, "b" * 10]
    assert dropped == 1


def test_fit_cuts_single_huge_block_on_line_and_closes_fence() -> None:
    block = "```text\n" + "x" * 30 + "\n" + "y" * 30 + "\n```"
    kept, _ = fit_blocks([block], 50)
    assert kept[0].endswith("\n```")
    assert "y" not in kept[0]


def test_document_never_cuts_inside_details() -> None:
    findings = [f"**Achado {i}**\n\n" + _log(400) for i in range(80)]
    text = document(BRAND, "Relatório", ["<!-- marcador -->", *findings, details("Plano", "x")])
    assert len(text) <= BODY_LIMIT
    assert text.count("<details") == text.count("</details>")
    assert text.count("```") % 2 == 0
    assert "<!-- marcador -->" in text
    assert "**Achado 79**" in text  # os achados ficam; os logs recolhidos saem primeiro
    assert "[relatório completo no job](https://ci.test/run/1)" in text
    assert text.rstrip().endswith("</sub>")


def test_document_small_is_untouched() -> None:
    text = document(BRAND, "T", ["a", _log(2)])
    assert "encurtado" not in text
    assert _log(2) in text
