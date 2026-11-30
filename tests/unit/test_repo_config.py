import argparse
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from hermes.contracts.repo_config import HermesRepoConfig
from hermes.entrypoints.event_context import repo_config


def _config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "version": 2,
        "produto": "pagamentos-api",
        "ciclo": {
            "ambientes": [
                {"nome": "dev", "automatico": True},
                {"nome": "prod", "promove_de": "dev", "producao": True},
            ]
        },
        "seguranca": {"nivel": "bronze"},
        "engine": {"ref": "hermes/v0.1.0"},
    }
    base.update(overrides)
    return base


def test_minimal_config_is_valid_and_defaults_block() -> None:
    cfg = HermesRepoConfig.model_validate(_config())
    assert cfg.seguranca.modo == "block"


@pytest.mark.parametrize(
    ("patch", "message"),
    [
        ({"version": 1}, "version"),
        ({"extra": True}, "extra"),
        ({"engine": {"ref": "hermes/latest"}}, "ref"),
        ({"engine": {"ref": "main"}}, "ref"),
        ({"produto": "Pagamentos API"}, "produto"),
    ],
)
def test_rejects_invalid_top_level(patch: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        HermesRepoConfig.model_validate(_config(**patch))


@pytest.mark.parametrize(
    ("ambientes", "message"),
    [
        ([{"nome": "prod", "producao": True}], "promove_de"),
        (
            [
                {"nome": "dev"},
                {"nome": "prod", "promove_de": "dev", "producao": True, "automatico": True},
            ],
            "automática",
        ),
        ([{"nome": "dev"}, {"nome": "hml", "promove_de": "qa"}], "promove_de deve ser"),
        ([{"nome": "dev"}, {"nome": "dev", "promove_de": "dev"}], "repetidos"),
        ([{"nome": "dev", "promove_de": "x"}], "primeiro ambiente"),
    ],
)
def test_rejects_broken_chain(ambientes: list[dict[str, Any]], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        HermesRepoConfig.model_validate(_config(ciclo={"ambientes": ambientes}))


def test_hotfix_channel_requires_policy() -> None:
    ciclo = {"canais": ["hotfix_pr"], "ambientes": [{"nome": "dev"}]}
    with pytest.raises(ValidationError, match="hotfix"):
        HermesRepoConfig.model_validate(_config(ciclo=ciclo))


def test_pause_must_reference_existing_env() -> None:
    ciclo = {"ambientes": [{"nome": "dev"}], "entrega": {"pausar": ["prod"]}}
    with pytest.raises(ValidationError, match="inexistentes"):
        HermesRepoConfig.model_validate(_config(ciclo=ciclo))


@pytest.mark.parametrize("path", ["/abs", "../fora", "apps/../../x"])
def test_override_path_must_stay_in_repo(path: str) -> None:
    with pytest.raises(ValidationError, match="path"):
        HermesRepoConfig.model_validate(_config(alvos={"overrides": [{"path": path}]}))


def test_pr_approvers_come_from_the_base(tmp_path: Path) -> None:
    """O PR não troca a própria lista de aprovadores: com hermes.yml na base, vale a base."""
    base = Path("examples/hermes.yml").read_text(encoding="utf-8")
    head = base.replace("acme*leads", "intruso")
    (tmp_path / "hermes.yml").write_text(head, encoding="utf-8")
    args = argparse.Namespace(repo=tmp_path)

    def approvers(config: HermesRepoConfig) -> set[str]:
        return {a for env in config.ciclo.ambientes for a in env.aprovadores}

    assert "intruso" in approvers(repo_config(args, None, "org"))
    from_base = approvers(repo_config(args, None, "org", base_text=base))
    assert "intruso" not in from_base
    assert "acme*leads" in from_base
