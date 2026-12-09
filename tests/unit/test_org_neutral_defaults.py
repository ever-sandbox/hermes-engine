"""Padrões que saem da org em que o Hermes roda, nunca de um nome fixo no engine."""

import argparse

import pytest

from hermes.domain.registry import default_registry
from hermes.entrypoints.exec_context import ci_registry
from hermes.services.new_repo_context import NewRepoContext

ORG = "version: 1\nengine: {repo: acme/hermes-engine, ref: hermes/v0.43.0}\n"
ORG += "registry: registry.acme.example/hermes\naprovadores_padrao: [ana]\n"


def test_default_registry_is_the_owner_ghcr_in_lowercase() -> None:
    assert default_registry("Minha-Org") == "ghcr.io/minha-org"
    assert default_registry("") is None
    assert default_registry(None) is None


def test_ci_registry_prefers_variable_then_org_file_then_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY_OWNER", "Minha-Org")
    given = argparse.Namespace(registry="ghcr.io/outra")
    empty = argparse.Namespace(registry="")
    assert ci_registry(given, (ORG, "hermes-org.yml")) == "ghcr.io/outra"
    assert ci_registry(empty, (ORG, "hermes-org.yml")) == "registry.acme.example/hermes"
    assert ci_registry(empty, (None, "")) == "ghcr.io/minha-org"


def test_liquibase_image_follows_the_org_mirror_when_set() -> None:
    engine = NewRepoContext("minha-org", "Minha-Org/hermes-engine", "0.43.3", "ghcr.io/minha-org")
    assert engine.liquibase_image == "ghcr.io/minha-org/hermes-liquibase:0.43.3"
    mirror = "registry.acme.example/hermes-liquibase:0.43.3"
    org = NewRepoContext("acme", "acme/hermes-engine", "0.43.3", "ghcr.io/acme", "", mirror)
    assert org.liquibase_image == mirror
