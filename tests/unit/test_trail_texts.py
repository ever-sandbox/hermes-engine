"""Fase C: etapas do ciclo, título e corpo dos PRs de promoção."""

from hermes.domain.branding import DEFAULT_BRAND, Brand
from hermes.domain.promotion import EnvSpec
from hermes.domain.release import Candidate
from hermes.domain.trail import StageKind, StageState, code_pr_number, stages, step_label
from hermes.services.pr_texts import (
    Extras,
    ImageRow,
    candidate_body,
    promotion_body,
    rollback_body,
    title_suffix,
)
from hermes.services.trail import Trail, trail_comment

DEV = EnvSpec("dev", None, automatic=True, production=False, approvers=())
HOMOLOG = EnvSpec("homolog", "dev", automatic=False, production=False, approvers=(), smoke=True)
PROD = EnvSpec("prod", "homolog", automatic=False, production=True, approvers=("ana",))
PATH = stages([PROD, DEV, HOMOLOG])  # a ordem do hermes.yml não importa


def test_default_cycle_has_five_steps_with_the_candidate_before_production() -> None:
    assert [s.label for s in PATH] == ["código", "dev", "homolog", "candidata", "prod"]
    assert step_label(PATH, StageKind.ENV, "homolog") == "etapa 3/5"
    assert step_label(PATH, StageKind.CANDIDATE, "prod") == "etapa 4/5"
    assert step_label(PATH, StageKind.ENV, "prod") == "etapa 5/5"
    assert step_label(PATH, StageKind.ENV, "qa") == ""


def test_code_pr_number_comes_from_the_squash_subject() -> None:
    assert code_pr_number("feat(loja): filtro (#12)") == 12
    assert code_pr_number("hermes: promover dev (abc1234) (#13)") is None
    assert code_pr_number("feat: sem PR") is None


def test_title_keeps_the_prefix_and_adds_step_and_versions() -> None:
    rows = [
        ImageRow("loja", "i", "d", "1.4.0", before="1.3.2"),
        ImageRow("pix", "i", "d", "2.0.0", before="2.0.0"),
        ImageRow("web", "i", "d", "0.2.0"),
        ImageRow("gone", "", "", left_out="motivo"),
    ]
    suffix = title_suffix(PATH, StageKind.ENV, "homolog", rows)
    assert suffix == " · etapa 3/5 · loja 1.3.2 → 1.4.0, pix 2.0.0, +1"
    assert title_suffix((), StageKind.ENV, "homolog", rows[1:2]) == " · pix 2.0.0"


def test_promotion_body_says_where_it_is_who_approves_and_how_to_go_back() -> None:
    rows = [ImageRow("loja", "ghcr.io/acme/loja", "sha256:" + "a" * 64, "1.4.0", before="1.3.2")]
    body = promotion_body(DEFAULT_BRAND, HOMOLOG, "dev", "b" * 40, rows, Extras(path=PATH))
    assert "**Caminho (etapa 3/5):** código ✅ → dev ✅ → homolog ⏳ → candidata ○ → prod ○" in body
    assert "| `loja` | 1.3.2 → 1.4.0 |" in body
    assert "qualquer pessoa com acesso de escrita faz o merge" in body
    assert "o smoke roda e o Hermes abre a próxima etapa (**candidata**)" in body
    assert "**hermes-rollback** para `homolog`" in body
    prod = promotion_body(DEFAULT_BRAND, PROD, "homolog", "b" * 40, rows, Extras(path=PATH))
    assert "@ana, exceto quem abriu o PR" in prod
    assert "grava a tag de versão e o Release" in prod


def test_trail_comment_kicker_has_commit_as_code_and_update_time() -> None:
    trail = Trail(214, "7d2b9ad" + "0" * 33, {"api": "1.2.0"}, (StageState.DONE,) * len(PATH))
    text = trail_comment(DEFAULT_BRAND, PATH, trail, "09/12 14:05 UTC")
    assert "commit <code>7d2b9ad</code> · atualizado em 09/12 14:05 UTC" in text
    assert "PR #214" not in text
    assert "**Chegou à produção.** ✅" in text


def test_rollback_points_to_the_quarantine_guide() -> None:
    text = rollback_body(Brand(docs="https://docs.test/"), DEV, "smoke falhou", {"a.yaml": "x"})
    assert "[guia Liberar da quarentena](https://docs.test/guias/liberar-quarentena/)" in text
    assert "hermes quarentena" not in text


def test_candidate_body_names_the_destination_and_mentions_approvers_once() -> None:
    prod = EnvSpec("prod", "homolog", False, True, ("ana",), acceptors=("bia",))
    cand = Candidate(10, "homolog", "prod", "c" * 40)
    text = candidate_body(
        DEFAULT_BRAND,
        cand,
        "quem pode: veja em **O que acontece**",
        Extras(path=PATH, target=prod),
    )
    assert "imagens fixadas para prod: nada muda até o aceite" in text
    assert text.count("@bia") == 1
    assert "@bia, exceto quem abriu o PR" in text


def test_blocked_step_says_nothing_follows_until_a_fix() -> None:
    from hermes.domain.trail import blocked_text, path_line  # noqa: PLC0415

    dev, homolog = PATH[1], PATH[2]
    text = blocked_text(dev, homolog, failed=True)
    assert text.startswith("bloqueado em dev: a implantação não foi confirmada (DPL001: o CD")
    assert "a promoção para homolog não abre" in text
    assert "no prazo" in blocked_text(dev, homolog, failed=False)
    assert "a candidata para prod não abre" in blocked_text(PATH[2], PATH[3], failed=True)
    states = (StageState.DONE, StageState.FAILED, *(StageState.TODO,) * 3)
    assert path_line(PATH, states) == "código ✅ → dev ❌ → homolog ○ → candidata ○ → prod ○"


def test_blocked_trail_comment_has_the_blocked_next_step() -> None:
    states = (StageState.DONE, StageState.UNCONFIRMED, *(StageState.TODO,) * 3)
    trail = Trail(249, "38df579" + "0" * 33, {"api": None}, states, "bloqueado em dev: x")
    body = trail_comment(DEFAULT_BRAND, PATH, trail)
    assert "dev ⚠️ → homolog ○" in body
    assert "**Próximo passo:** bloqueado em dev: x." in body
    assert "Chegou à produção" not in body
