"""Quantos dias o modo dev do repositório já ficou ligado, pelo histórico do ``hermes.yml``.

O prazo de 90 dias vale por declaração e cada renovação o reinicia; o histórico da branch padrão
não: ele soma todos os dias, com o bloco ligado, desligado ou renovado (ADR 0030).
"""

import base64
from collections.abc import Sequence
from datetime import UTC, date, datetime

from pydantic import ValidationError

from hermes.adapters.git import GitRepo
from hermes.adapters.github import GitHubClient
from hermes.adapters.yaml_loader import ContractError, load_yaml
from hermes.contracts.org_config import DevMode
from hermes.domain.dev_mode import DevDeclaration
from hermes.services.snapshot import CONFIG_FILE

__all__ = ["api_history", "git_history"]


def _until(text: str | None) -> date | None:
    """Expiração do ``modo_dev``, mesmo de um arquivo que o contrato atual recusa."""
    try:
        doc = load_yaml(text or "", CONFIG_FILE)
        block = doc.get("modo_dev") if isinstance(doc, dict) else None
        found = DevMode.model_validate(block) if block is not None else None
    except (ContractError, ValidationError):
        return None
    return found.expira if found is not None and found.autoaprovacao else None


def git_history(repo: GitRepo, rev: str) -> list[DevDeclaration]:
    """Versões do ``hermes.yml`` até ``rev``, da mais antiga para a mais nova."""
    found = [
        DevDeclaration(when, _until(repo.read_file(sha, CONFIG_FILE)))
        for sha, when in repo.dated_history(rev, CONFIG_FILE)
    ]
    return found[::-1]


def api_history(gh: GitHubClient, repo: str) -> Sequence[DevDeclaration]:
    """O mesmo pela API (``setup org`` não tem clone)."""
    found: list[DevDeclaration] = []
    for item in gh.get_all(f"/repos/{repo}/commits?path={CONFIG_FILE}") or []:
        content = gh.get(f"/repos/{repo}/contents/{CONFIG_FILE}?ref={item['sha']}")
        text = base64.b64decode(content["content"]).decode() if content else None
        stamp = datetime.fromisoformat(str(item["commit"]["committer"]["date"]))
        found.append(DevDeclaration(stamp.astimezone(UTC).date(), _until(text)))
    return found[::-1]
