"""QUA001 a QUA003: o que o CI barra no PR e como se libera um digest (ADR 0028)."""

from pathlib import Path

import pytest

from hermes.adapters.yaml_loader import dump_yaml
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.four_eyes import PrPeople
from hermes.domain.freeze import PrIdentity
from hermes.domain.quarantine import Rejected
from hermes.services.quarantine_rules import QuarantineCheck, quarantine_findings
from tests.integration.delivery_world import World, new_world, overlay
from tests.integration.test_cli import commit, write
from tests.integration.test_quarantine import _active, _promoted, _rejected_in_prod, _rolled_back
from tests.unit.pr_fakes import PeopleFakes


@pytest.fixture
def world(tmp_path: Path) -> World:
    return new_world(tmp_path)


def _check(
    world: World,
    files: dict[str, str | None],
    reviews: bool = True,
    title: str = "chore: x",
    rollback: bool = False,
    people: PrPeople | None = None,
) -> list:  # type: ignore[type-arg]
    config: HermesRepoConfig = world.config
    check = QuarantineCheck(
        world.repo,
        world.tip,
        config,
        PrIdentity(1, title, "x"),
        list(files),
        files.get,
        rollback=rollback,
    )

    class Prs(PeopleFakes):
        def author_and_reviews(self, _n: int) -> tuple[str, list[tuple[str, str]]]:
            return "bob", [("ana", "APPROVED")] if reviews else [("bob", "APPROVED")]

    prs = Prs()
    prs.people = people or PrPeople()
    return quarantine_findings(prs, check)  # type: ignore[arg-type]


def _release(found: Rejected, **over: str) -> tuple[str, str]:
    doc = {
        "ambiente": found.env,
        "alvo": found.target,
        "digest": found.digest,
        "rollback": found.rollback,
        "motivo": "a falha era do banco, não da imagem",
        **over,
    }
    return ".hermes/quarentena/dev-loja.yml", dump_yaml(doc)


def test_pr_that_reintroduces_the_digest_is_blocked(world: World) -> None:
    path = overlay("loja", "dev")
    _promoted(world, "v2")
    bad = (world.root / path).read_text()
    _rolled_back(world)
    [finding] = _check(world, {path: bad})
    assert finding.rule_id == "QUA001"
    assert finding.waivable is False
    assert _check(world, {path: (world.root / path).read_text()}) == []
    assert [f.rule_id for f in _check(world, {path: bad}, rollback=True)] == ["QUA001"]


@pytest.mark.lento
def test_candidate_pr_with_a_rejected_digest_is_blocked(world: World) -> None:
    bad = _rejected_in_prod(world)
    doc = {"para": "prod", "alvos": {"loja": {"imagem": "i", "digest": bad}}}
    found = _check(world, {"infra/releases/candidata-9.yaml": dump_yaml(doc)})
    assert [f.rule_id for f in found] == ["QUA001"]


def test_proven_rollback_ignores_the_rejection_of_the_previous_environment(world: World) -> None:
    world.run(world.push("fix: loja", loja="v2"))
    world.deliver("dev")
    files = dict(world.promotion("homolog").files)
    _rolled_back(world)
    assert [f.rule_id for f in _check(world, files)] == ["QUA001"]
    assert _check(world, files, rollback=True) == []


def test_release_needs_review_and_then_the_digest_returns(world: World) -> None:
    bad = _promoted(world, "v2")
    _rolled_back(world)
    path, text = _release(_active(world)[0])
    assert [f.rule_id for f in _check(world, {path: text}, reviews=False)] == ["QUA003"]
    assert _check(world, {path: text}) == []
    write(world.root, path, text)
    sha = commit(world.root, "chore: libera loja em dev")
    assert _active(world) == []
    world.run(sha)  # o push da liberação já retoma o target
    world.merge(world.promotion("dev").number)
    assert world.deployed("dev")["loja"] == bad


def _freed(world: World) -> str:
    path, text = _release(_active(world)[0])
    write(world.root, path, text)
    return commit(world.root, "chore: libera loja")


@pytest.mark.lento
def test_release_resumes_the_target_in_a_later_environment(world: World) -> None:
    """O digest já está no ambiente anterior: nenhum build novo o levaria."""
    world.run(world.push("fix: loja", loja="v2"))
    world.deliver("dev")
    world.deliver("homolog")
    bad = world.deployed("homolog")["loja"]
    world.run(_rolled_back(world, "homolog"))
    world.run(world.push("fix: web", web="v2"))
    world.merge(world.promotion("dev").number)  # a execução deste merge não rodou
    world.smoked.clear()
    lines = world.run(_freed(world))
    assert any("liberação da quarentena em homolog: retomando loja" in line for line in lines)
    assert "loja" in world.promotion("homolog").targets
    world.merge(world.promotion("homolog").number)
    assert world.deployed("homolog")["loja"] == bad


@pytest.mark.lento
def test_release_in_production_opens_the_candidate_again(world: World) -> None:
    _rejected_in_prod(world)
    assert not world.open("hermes/candidata-prod-")
    world.run(_freed(world))
    [candidate] = world.open("hermes/candidata-prod-")
    assert candidate.targets == {"loja"}


@pytest.mark.lento
def test_release_respects_a_frozen_production(world: World) -> None:
    _rejected_in_prod(world)
    path = world.root / "hermes.yml"
    path.write_text(
        path.read_text().replace("  ambientes:", "  entrega: {pausar: [prod]}\n  ambientes:")
    )
    commit(world.root, "chore: congela")
    lines = world.run(_freed(world))
    assert any("prod congelado" in line for line in lines)
    assert not world.open("hermes/candidata-prod-")


@pytest.mark.lento
def test_release_of_another_rollback_resumes_nothing(world: World) -> None:
    _rejected_in_prod(world)
    path, text = _release(_active(world)[0], rollback="0" * 40)
    write(world.root, path, text)
    world.run(commit(world.root, "chore: libera errado"))
    assert not world.open("hermes/candidata-prod-")


def test_release_of_one_rollback_does_not_cover_the_next(world: World) -> None:
    bad = _promoted(world, "v2")
    _rolled_back(world)
    path, text = _release(_active(world)[0])
    write(world.root, path, text)
    world.run(commit(world.root, "chore: libera loja em dev"))
    world.merge(world.promotion("dev").number)
    _rolled_back(world)
    assert [r.digest for r in _active(world)] == [bad]


def test_release_is_refused_when_wrong_mixed_or_changed(world: World) -> None:
    _promoted(world, "v2")
    _rolled_back(world)
    path, text = _release(_active(world)[0])

    def rules(files: dict[str, str | None]) -> list[str]:
        return [f.rule_id for f in _check(world, files)]

    assert rules({path: text, "apps/x.txt": "x"}) == ["QUA002"]
    assert rules({path: _release(_active(world)[0], rollback="0" * 40)[1]}) == ["QUA002"]
    assert rules({path: _release(_active(world)[0], motivo="curto")[1]}) == ["QUA002"]
    assert rules({path: _release(_active(world)[0], extra="x")[1]}) == ["QUA002"]
    write(world.root, path, text)
    commit(world.root, "chore: libera loja em dev")
    assert "QUA002" in rules({path: None})
    assert "QUA002" in rules({path: text + "# x\n"})


def test_pr_without_environment_changes_does_not_read_the_history(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*_: object) -> None:
        raise AssertionError

    monkeypatch.setattr("hermes.services.quarantine_rules.load_quarantine", never)
    assert _check(world, {"apps/backend/loja/src.java": "x"}) == []


@pytest.mark.lento
def test_pr_that_keeps_the_digest_already_there_is_not_blocked(world: World) -> None:
    """dev rejeitou o digest que homolog já roda: mexer no overlay de homolog continua livre."""
    world.run(world.push("fix: loja", loja="v2"))
    world.deliver("dev")
    world.deliver("homolog")
    _rolled_back(world)
    path = overlay("loja", "homolog")
    assert _check(world, {path: (world.root / path).read_text() + "namePrefix: a-\n"}) == []


def test_existing_release_file_is_never_rewritten(world: World) -> None:
    """Nem um arquivo estragado vira liberação por edição: a liberação é um arquivo novo."""
    _promoted(world, "v2")
    _rolled_back(world)
    path, text = _release(_active(world)[0])
    write(world.root, path, "ambiente: [")
    commit(world.root, "chore: estraga")
    assert [f.rule_id for f in _check(world, {path: text})] == ["QUA002"]


@pytest.mark.lento
def test_rejected_digest_does_not_enter_the_next_environment(world: World) -> None:
    """O PR de homolog aberto com o digest que dev rejeitou é barrado, e o pedido também."""
    world.run(world.push("fix: loja", loja="v2"))
    world.deliver("dev")
    found = world.promotion("homolog")
    _rolled_back(world)
    assert [f.rule_id for f in _check(world, dict(found.files))] == ["QUA001"]


def test_pr_with_a_rebuilt_image_of_the_rejected_content_is_blocked(world: World) -> None:
    path, origin = (
        overlay("loja", "dev"),
        overlay("loja", "dev").replace("kustomization.yaml", "hermes-origem.yaml"),
    )
    bad = _promoted(world, "v2")
    files = {p: (world.root / p).read_text() for p in (path, origin)}
    _rolled_back(world)
    rebuilt = {p: t.replace(bad, "sha256:" + "7" * 64) for p, t in files.items()}
    assert [f.rule_id for f in _check(world, dict(rebuilt))] == ["QUA001"]
    other = {path: rebuilt[path]}
    assert _check(world, dict(other)) == []  # sem origem, só o digest diz algo


def test_who_pushed_to_the_release_does_not_approve_it(world: World) -> None:
    _promoted(world, "v2")
    _rolled_back(world)
    path, text = _release(_active(world)[0])
    pushed = PrPeople(pushers=frozenset({"ana"}))
    assert [f.rule_id for f in _check(world, {path: text}, people=pushed)] == ["QUA003"]
