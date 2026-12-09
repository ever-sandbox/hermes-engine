"""Comentário do PR legível: regra com nome e link, log fora da tabela, rótulos humanos."""

import re
from datetime import UTC, datetime
from pathlib import Path

from hermes.adapters.containers import RunResult
from hermes.contracts.report import (
    FindingModel,
    GateResult,
    HermesReport,
    Plan,
    RunInfo,
    SecurityInfo,
    TargetPlan,
)
from hermes.domain.branding import Brand
from hermes.domain.findings import RULE_ID_PATTERN, ExitCode, FindingClass, Severity
from hermes.domain.levels import Enforcement, Gate, GateMode, SecurityLevel
from hermes.domain.overlay_images import ImageRef
from hermes.domain.release import Candidate
from hermes.domain.rule_titles import RULE_TITLE, rule_label, rule_url
from hermes.domain.status import CheckStatus
from hermes.services import execute
from hermes.services.pr_texts import candidate_tags
from hermes.services.report_markdown import gate_markdown, report_markdown

SRC = Path(__file__).resolve().parents[2] / "src" / "hermes"
DOCS = "https://docs.example/hermes/"
SHA = "b" * 40
NOW = datetime(2026, 12, 8, tzinfo=UTC)
D1 = "sha256:" + "1" * 64
LOG = "#5 [2/3] RUN make\nerror: make: *** [build] Error 2\nfalhou | com pipe"


def _finding(rule: str, message: str, fix: str = "corrija", **kw: object) -> FindingModel:
    base = {
        "rule_id": rule,
        "severity": Severity.BLOCK,
        "finding_class": FindingClass.VALIDATION,
        "message": message,
        "fix": fix,
    }
    return FindingModel.model_validate({**base, **kw})


def _report(
    findings: tuple[FindingModel, ...] = (),
    gates: tuple[GateResult, ...] = (),
    targets: tuple[TargetPlan, ...] = (),
) -> HermesReport:
    blocked = any(f.severity == Severity.BLOCK for f in findings)
    return HermesReport(
        schema_version="hermes-report/v1",
        engine={"version": "0.42.1", "ref": "hermes/v0.42.1"},
        run=RunInfo(
            repo="acme/app", sha=SHA, event="pull_request", started_at=NOW, finished_at=NOW
        ),
        verdict=CheckStatus.FAILED if blocked else CheckStatus.PASSED,
        exit_code=ExitCode.CHECK_FAILED if blocked else ExitCode.PASS,
        plan=Plan(hash="h", targets=targets, waves=()),
        gates=gates,
        findings=findings,
        security=SecurityInfo(level=SecurityLevel.WOOD, mode=GateMode.BLOCK),
    )


# ------------------------------------------------------------------ nomes das regras


def test_every_rule_id_the_engine_emits_has_a_title() -> None:
    """Todo ID de regra escrito no código tem nome curto (e, pelo catálogo, uma âncora)."""
    pattern = re.compile(r"[\"']([A-Z]{2,4}[0-9]{3})[\"']")
    not_rules = {"RS256"}  # algoritmo do JWT das Apps
    found = {
        rule
        for path in SRC.rglob("*.py")
        for rule in pattern.findall(path.read_text(encoding="utf-8"))
        if re.match(RULE_ID_PATTERN, rule)
    } - not_rules
    assert {"TBD001", "DB006", "BLD001", "CFG001"} <= found
    assert sorted(found - RULE_TITLE.keys()) == []


def test_every_title_is_in_the_rules_catalog() -> None:
    catalog = (SRC.parents[1] / "docs" / "referencia" / "regras.md").read_text(encoding="utf-8")
    assert [r for r in RULE_TITLE if f"| {r} |" not in catalog] == []


def test_rule_label_and_link() -> None:
    assert rule_label("TBD001") == "TBD001 · branch longa"
    assert rule_label("XYZ999") == "XYZ999"
    assert rule_url("TBD001", DOCS) == "https://docs.example/hermes/referencia/regras/#tbd001"
    assert rule_url("TBD001", None) is None


# ------------------------------------------------------------------ comentário do PR


def test_blocking_finding_leaves_the_table_and_the_log_folds() -> None:
    bld = _finding(
        "BLD001",
        f"o build da imagem falhou em `api` (`api/Dockerfile`):\n{LOG}",
        "Reproduza com `docker build -f api/Dockerfile .`.",
        location="api",
    )
    text = report_markdown(_report((bld,)), Brand(docs=DOCS))
    link = f"{DOCS}referencia/regras/#bld001"
    head = f"**[`BLD001` · build da imagem falhou]({link})** · `api`"
    assert head in text
    assert "**O que aconteceu:** o build da imagem falhou em `api` (`api/Dockerfile`)." in text
    assert "<summary>Trecho do log</summary>" in text
    assert "```text\n#5 [2/3] RUN make\n" in text  # o log fica em linhas, sem escapar o pipe
    assert "falhou | com pipe" in text
    assert "| Regra |" not in text.split("#### Gates")[0]


def test_multiline_fix_keeps_the_dockerfile_as_code() -> None:
    bld = _finding(
        "BLD001",
        "o build da imagem de migração do banco (`api-banco`) falhou:\nerro",
        "Confira banco.imagem_base. Um Dockerfile equivalente:\nFROM base\nCOPY a/ /b/",
        location="api",
    )
    text = report_markdown(_report((bld,)))
    assert "**Como corrigir:** Confira banco.imagem_base. Um Dockerfile equivalente" in text
    assert "```text\nFROM base\nCOPY a/ /b/\n```" in text


def test_one_line_warning_stays_in_the_table_with_the_rule_link() -> None:
    warn = _finding("TBD002", "PR grande: 900 linhas", severity=Severity.WARN)
    text = report_markdown(_report((warn,)), Brand(docs=DOCS))
    row = "| [`TBD002` · PR grande](https://docs.example/hermes/referencia/regras/#tbd002) |"
    assert row in text


def test_without_docs_the_rule_has_a_name_but_no_link() -> None:
    warn = _finding("TBD001", "branch de 9 dias", severity=Severity.WARN)
    text = gate_markdown(_report((warn,)), "politica")
    assert "`TBD001` · branch longa" in text
    assert "](" not in text.split("#### ⚠️ Avisos")[1].split("\n\n")[1]


def test_infrastructure_only_says_it_is_not_your_code() -> None:
    inf = _finding(
        "INF001", "infraestrutura: x não pôde rodar:\nboom", finding_class="infrastructure"
    )
    text = report_markdown(_report((inf,)))
    assert "**Falha de infraestrutura, não é o seu código.**" in text
    assert "Re-run failed jobs" in text


def test_migration_build_has_its_own_row() -> None:
    gates = (
        GateResult(gate=Gate.BUILD, target="api", enforcement="block", status="passed"),
        GateResult(gate=Gate.BUILD, target="api-banco", enforcement="block", status="passed"),
    )
    target = TargetPlan(id="api", path="api", stack="python", selected=True, reasons=("mudou",))
    text = report_markdown(_report(gates=gates, targets=(target,)))
    assert "| Build da imagem · `api` |" in text
    assert "| Imagem de migração · `api` |" in text


def test_header_says_the_security_level_in_words() -> None:
    text = report_markdown(_report())
    assert "segurança <b>wood</b> (bloqueia)" in text
    assert "modo <b>" not in text


def test_nothing_selected_hides_the_plan_and_an_unknown_image_hides_the_column() -> None:
    assert "Plano" not in report_markdown(_report())
    target = TargetPlan(id="api", path="api", stack="python", selected=True, reasons=("mudou",))
    text = report_markdown(_report(targets=(target,)))
    assert "| Target | Stack | Por que entrou |" in text


# ------------------------------------------------------------------ textos do gate


def test_gate_message_uses_the_gate_name_and_target() -> None:
    failed = RunResult(False, 2, "error: boom", 1.0)
    _, found = execute._judge(Gate.TEST, Enforcement.BLOCK, failed, "api")
    assert found is not None
    assert found.message.startswith("Build e testes: o comando terminou com erro em `api`:")
    assert "exit" not in found.message
    assert "alvo" not in found.message
    _, repo = execute._judge(Gate.TEST, Enforcement.BLOCK, failed, None)
    assert repo is not None
    assert repo.message.startswith("Build e testes: o comando terminou com erro no repositório:")


# ------------------------------------------------------------------ candidata


def test_candidate_tag_is_the_real_one() -> None:
    one = Candidate(10, "hml", "prd", SHA, {"api": ImageRef("r/api", D1)}, {"api": "0.4.0"})
    assert candidate_tags(one) == "`v0.4.0-rc.10`"
    bare = Candidate(10, "hml", "prd", SHA, {"api": ImageRef("r/api", D1)})
    assert candidate_tags(bare) == "`rc.10`"
    two = Candidate(
        10,
        "hml",
        "prd",
        SHA,
        {"api": ImageRef("r/api", D1), "web": ImageRef("r/web", D1)},
        {"api": "0.4.0", "web": "1.2.0"},
    )
    assert candidate_tags(two) == "`v<versão>-rc.10` em cada imagem (versões em Imagens)"
