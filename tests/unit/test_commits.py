from hermes.domain.ci_event import facts_from_event
from hermes.domain.commits import title_finding
from hermes.domain.versioning import commit_level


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
