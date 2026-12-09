import pytest

from hermes.domain.ci_event import facts_from_event
from hermes.domain.commits import title_finding
from hermes.domain.versioning import commit_level, content_level, explicit_levels


def test_conventional_titles_pass() -> None:
    for title in (
        "feat(loja-api): frete grátis",
        "fix: corrige arredondamento",
        "feat(loja-api)!: remove rota v0",
        "chore(hermes): engine hermes/v0.20.7",
        "revert: mensagem da rota raiz",
    ):
        assert title_finding(title, "feat/x") is None, title


def test_non_conventional_title_blocks() -> None:
    finding = title_finding("Ajustes no frete", "feat/frete")
    assert finding is not None
    assert finding.rule_id == "CMT001"
    assert not finding.waivable
    assert title_finding("feature: frete", "x") is not None
    assert title_finding("fix:sem espaço", "x") is not None


def test_hermes_prs_and_non_pr_events_are_exempt() -> None:
    assert title_finding("hermes: promover dev (abc1234)", "hermes/promover-dev-abc1234") is None
    assert title_finding(None, None) is None


def test_pr_event_carries_title_and_branch() -> None:
    payload = {
        "pull_request": {
            "number": 7,
            "title": "fix: x",
            "head": {"sha": "a" * 40, "ref": "fix/x"},
            "base": {"sha": "b" * 40},
        }
    }
    facts = facts_from_event("pull_request", payload, "c" * 40)
    assert (facts.pr_title, facts.pr_branch) == ("fix: x", "fix/x")


def test_version_footer_accepts_accent() -> None:
    units = ["loja-api"]
    assert commit_level("docs: x\n\nVersão: loja-api=minor", "loja-api", units) == "minor"
    assert commit_level("docs: x\n\nVersao: loja-api=minor", "loja-api", units) == "minor"


@pytest.mark.parametrize(
    "title",
    [
        'Revert "fix: usuário por nome no Dockerfile"',
        'Revert "feat(loja-api)!: troca o contrato"',
        'Revert "Revert "fix: x""',
        'Revert "fix: x" (#249)',
    ],
)
def test_github_revert_button_title_passes(title: str) -> None:
    assert title_finding(title, "revert-249-fix/x") is None


@pytest.mark.parametrize("title", ['Revert "ajustes"', 'Revert "fix: x', "Revert fix: x"])
def test_github_revert_of_an_invalid_title_still_fails(title: str) -> None:
    assert title_finding(title, "revert-1-x") is not None


@pytest.mark.parametrize(
    "message",
    [
        'Revert "feat!: troca o contrato" (#251)\n\nReverts acme/loja#249',
        'Revert "feat(loja-api): filtro" (#251)\n\nBREAKING CHANGE: citado no corpo revertido',
    ],
)
def test_github_revert_squash_bumps_only_patch(message: str) -> None:
    units = ["loja-api"]
    assert commit_level(message, "loja-api", units) == ""
    assert content_level([commit_level(message, "loja-api", units)]) == "patch"
    assert explicit_levels(message) == frozenset({""})
