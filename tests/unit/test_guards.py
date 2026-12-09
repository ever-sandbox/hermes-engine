from pathlib import Path

from tools.guards import check_literals, check_sizes, check_workflows, forbidden_terms
from tools.verdict import status_request, verdict

CONFIG = {
    "max-file-lines": 5,
    "warn-file-lines": 3,
    "size-paths": ["src"],
    "literal-paths": ["."],
    "literal-exclude": [".git"],
    "workflow-paths": ["wf"],
}


def test_size_limits(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "big.py").write_text("x=1\n" * 6)
    (tmp_path / "src" / "mid.py").write_text("x=1\n" * 4)
    result = {v.location: v.blocking for v in check_sizes(tmp_path, CONFIG)}
    assert result == {"src/big.py": True, "src/mid.py": False}


def test_terms_come_from_env_and_local_file(tmp_path: Path) -> None:
    (tmp_path / ".hermes-forbidden").write_text("Interna\n")
    assert forbidden_terms(tmp_path, {"HERMES_FORBIDDEN_LITERALS": "acme-corp, X"}) == [
        "acme-corp",
        "interna",
        "x",
    ]


def test_literals_found_case_insensitive_and_local_file_ignored(tmp_path: Path) -> None:
    (tmp_path / ".hermes-forbidden").write_text("segredo-org\n")
    (tmp_path / "a.md").write_text("fala da SEGREDO-ORG aqui")
    (tmp_path / "b.md").write_text("limpo")
    found = check_literals(tmp_path, CONFIG, ["segredo-org"])
    assert [v.location for v in found] == ["a.md"]


def test_workflow_run_must_be_single_call(tmp_path: Path) -> None:
    (tmp_path / "wf").mkdir()
    (tmp_path / "wf" / "ci.yml").write_text(
        "jobs:\n"
        "  a:\n"
        "    steps:\n"
        "      - run: uv run pytest\n"
        "      - run: make a && make b\n"
        "      - run: |\n"
        "          echo 1\n"
        "          echo 2\n"
        "      - run: if [ x ]; then y; fi\n"
    )
    found = [v.location.split(":")[1] for v in check_workflows(tmp_path, CONFIG)]
    assert found == ["a.steps[1]", "a.steps[2]", "a.steps[3]"]


def test_verdict_requires_every_job_success() -> None:
    assert verdict({"a": {"result": "success"}}) == []
    assert verdict({"a": {"result": "success"}, "b": {"result": "skipped"}}) == ["b: skipped"]
    assert verdict({}) != []


def test_no_expression_goes_straight_to_the_shell(tmp_path: Path) -> None:
    (tmp_path / "wf").mkdir()
    (tmp_path / "wf" / "x.yml").write_text(
        "jobs:\n"
        "  a:\n"
        "    steps:\n"
        '      - run: hermes rollback --motivo "${{ inputs.motivo }}"\n'
        '      - run: echo "${{ github.event.pull_request.title }}"\n'
        '      - run: uvx --from "x@${{ inputs.engine-ref }}" hermes ci\n'
        '      - run: hermes ci --registry "${{vars.HERMES_REGISTRY}}"\n'
        '      - run: hermes rollback --motivo "$HERMES_MOTIVO"\n'
    )
    found = [v.location.split(":")[1] for v in check_workflows(tmp_path, CONFIG)]
    assert found == ["a.steps[0]", "a.steps[1]", "a.steps[2]", "a.steps[3]"]


def test_actions_pinned_by_full_sha_with_version_note(tmp_path: Path) -> None:
    sha = "3d3c42e5aac5ba805825da76410c181273ba90b1"
    (tmp_path / "wf").mkdir()
    (tmp_path / "wf" / "x.yml").write_text(
        "jobs:\n"
        "  a:\n"
        "    steps:\n"
        f"      - uses: actions/checkout@{sha} # v7.0.1\n"
        "      - uses: actions/checkout@v7\n"
        "      - uses: actions/checkout@3d3c42e # v7.0.1\n"
        f"      - uses: actions/checkout@{sha}\n"
        f"      - uses: actions/checkout@{sha} # v7\n"
        "      - name: token\n"
        f"        uses: acme/action@{sha} # v1.2.3\n"
        "      - uses: ./local-action\n"
    )
    found = [v.location.split(":")[1] for v in check_workflows(tmp_path, CONFIG)]
    assert found == ["5", "6", "7", "8"]


def test_green_verdict_becomes_the_hermes_ci_status_only_on_a_pull_request() -> None:
    env = {"GITHUB_REPOSITORY": "acme/hermes-engine", "GITHUB_TOKEN": "t"}
    assert status_request(env) is None
    assert status_request({**env, "HERMES_CI_STATUS_SHA": ""}) is None
    request = status_request({**env, "HERMES_CI_STATUS_SHA": "a" * 40})
    assert request is not None
    assert (
        request.full_url == f"https://api.github.com/repos/acme/hermes-engine/statuses/{'a' * 40}"
    )
    assert b'"context": "Hermes CI"' in (request.data or b"")
