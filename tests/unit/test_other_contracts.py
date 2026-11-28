from datetime import date
from typing import Any

import pytest
from pydantic import ValidationError

from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.waivers import Waiver


def _org(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "version": 1,
        "engine": {"repo": "acme/hermes-engine", "ref": "hermes/v0.1.0"},
        "registry": "ghcr.io/acme",
        "aprovadores_padrao": ["acme*plataforma"],
    }
    base.update(overrides)
    return base


def test_org_defaults() -> None:
    org = HermesOrgConfig.model_validate(_org())
    assert org.runner == "ubuntu-latest"
    assert "secrets" in org.waivers.nunca_dispensaveis


@pytest.mark.parametrize(
    "patch",
    [{"aprovadores_padrao": []}, {"registry": "GHCR.IO"}, {"waivers": {"max_dias": 0}}],
)
def test_org_rejects_invalid(patch: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        HermesOrgConfig.model_validate(_org(**patch))


def test_waiver_must_expire_after_creation() -> None:
    with pytest.raises(ValidationError, match="expira"):
        Waiver(
            regra="sast",
            dono="acme*time",
            justificativa="justificativa suficientemente longa",
            criado=date(2026, 1, 2),
            expira=date(2026, 1, 1),
        )


def test_waiver_needs_real_justification() -> None:
    with pytest.raises(ValidationError, match="justificativa"):
        Waiver(
            regra="sast",
            dono="acme*time",
            justificativa="porque sim",
            criado=date(2026, 1, 1),
            expira=date(2026, 2, 1),
        )
