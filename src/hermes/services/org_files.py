"""Arquivos do repo ``.github`` no ``hermes setup org``: sempre por PR, sem tocar no que não é
do Hermes, e as etiquetas do pedido de repositório (ADR 0038)."""

import difflib
import re
from collections.abc import Iterator
from functools import partial

from hermes.adapters.github import GitHubClient
from hermes.adapters.worktree import read_template
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.domain.new_repo_request import LABELS
from hermes.services.org_proposal import proposal_step
from hermes.services.setup_step import Step

__all__ = [
    "GENERATED_MARK",
    "GOVERNANCE_WORKFLOW",
    "NEW_REPO_WORKFLOW",
    "ORG_FILE",
    "files_steps",
    "label_steps",
    "org_files",
]

ORG_FILE = "hermes-org.yml"
GOVERNANCE_WORKFLOW = ".github/workflows/hermes-governanca.yml"
NEW_REPO_WORKFLOW = ".github/workflows/hermes-novo-repo.yml"
NEW_REPO_SINCE = (0, 43, 0)
"""Primeira versão do engine com o ``novo-repo.yml`` reutilizável (ADR 0038)."""


def _caller(name: str, config: HermesOrgConfig) -> str:
    values = {"ENGINE_REPO": config.engine.repo, "ENGINE_REF": config.engine.ref}
    workflow = read_template(name)
    for key, value in values.items():
        workflow = workflow.replace(f"@@{key}@@", value)
    return workflow


def _has_new_repo(ref: str) -> bool:
    """O engine fixado no hermes-org.yml já tem o ``novo-repo.yml``? (caller antes dele quebra)"""
    found = re.fullmatch(r"hermes/v(\d+)\.(\d+)\.(\d+)", ref)
    return found is None or tuple(int(n) for n in found.groups()) >= NEW_REPO_SINCE


def org_files(config: HermesOrgConfig, text: str) -> dict[str, tuple[str, str]]:
    """Arquivos do repo ``.github``: caminho -> (conteúdo, mensagem do commit)."""
    files = {
        ORG_FILE: (text, "chore: hermes-org.yml via hermes setup org"),
        GOVERNANCE_WORKFLOW: (
            _caller("governance-caller.yml.tmpl", config),
            "chore: governança diária via hermes setup org",
        ),
    }
    if _has_new_repo(config.engine.ref):
        files[NEW_REPO_WORKFLOW] = (
            _caller("novo-repo-caller.yml.tmpl", config),
            "chore: pedido de repositório por issue via hermes setup org",
        )
    return files


def label_steps(gh: GitHubClient, org: str) -> Iterator[Step]:
    """Etiquetas do pedido de repositório por issue no ``.github`` (ADR 0038)."""
    repo = f"{org}/.github"
    if gh.get(f"/repos/{repo}") is None:
        return
    found = {str(label.get("name", "")) for label in gh.get_all(f"/repos/{repo}/labels") or []}
    for name, (color, description) in LABELS.items():
        target = f"{repo} etiqueta {name}"
        if name in found:
            yield Step("ok", target, "existe")
            continue
        body = {"name": name, "color": color, "description": description}
        yield Step(
            "criar", target, description, partial(gh.call, "POST", f"/repos/{repo}/labels", body)
        )


GENERATED_MARK = "gerado por hermes setup org"
"""Primeira linha dos workflows que o ``hermes setup org`` grava no ``.github``."""


def _ours(path: str, text: str) -> bool:
    """O arquivo que já está no ``.github`` é do Hermes? (senão, o Hermes não o toca)

    Workflow: pela marca da primeira linha. ``hermes-org.yml``: é a configuração do Hermes se
    for um ``hermes-org.yml`` válido."""
    if path == ORG_FILE:
        try:
            parse_contract(text, ORG_FILE, HermesOrgConfig)
        except ContractError:
            return False
        return True
    first = next(iter(text.splitlines()), "")
    return GENERATED_MARK in first.lower()


def _line_diff(old: str, new: str) -> str:
    """``+N -M linhas`` entre o arquivo atual e o desejado (o PR mostra o resto)."""
    lines = list(difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0))
    added = sum(1 for line in lines if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in lines if line.startswith("-") and not line.startswith("---"))
    return f"+{added} -{removed} linhas"


def files_steps(gh: GitHubClient, org: str, files: dict[str, tuple[str, str]]) -> Iterator[Step]:
    """Arquivos do ``.github`` sempre por PR: nada é gravado direto na branch padrão.

    Arquivo que já existe e não é do Hermes (``_ours``) fica como está: vira pendência. Só um
    ``.github`` ainda vazio (sem branch, nada a sobrescrever) recebe os arquivos direto."""
    repo = f"{org}/.github"
    if gh.get(f"/repos/{repo}") is None:
        detail = "repositório não existe: crie o .github (vazio serve) e rode de novo"
        yield Step("pendente", repo, detail)
        return
    empty = not gh.get(f"/repos/{repo}/branches")
    changed: dict[str, str] = {}
    for path, (text, message) in files.items():
        target, found = f"{repo}:{path}", gh.read_file(repo, path)
        if found is not None and found[0] == text:
            yield Step("ok", target, "igual ao desejado")
        elif found is not None and not _ours(path, found[0]):
            detail = "arquivo existente não gerado pelo Hermes: mescle à mão (não é alterado)"
            yield Step("pendente", target, detail)
        elif empty:
            yield Step("criar", target, "", partial(gh.write_file, repo, path, text, message))
        else:
            changed[path] = text
            if found is None:
                yield Step("criar", target, "pelo PR abaixo")
            else:
                diff = _line_diff(found[0], text)
                yield Step("atualizar", target, f"pelo PR abaixo ({diff})")
    if changed:
        yield proposal_step(gh, repo, changed)
