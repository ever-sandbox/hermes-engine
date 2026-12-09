"""Um commit com vários arquivos pela Git Data API: árvore, commit e só então a branch.

A branch muda numa escrita só. Cada PR do Hermes tem um push por abertura ou atualização (a
checagem de quatro olhos lê a atividade da branch) e uma queda no meio não deixa arquivo faltando.
Autor e committer não são informados: valem os da conta do token, como na API de conteúdo, e o
GitHub assina o commit quando o token é de uma App.
"""

import base64
from collections.abc import Mapping
from typing import Any

from hermes.adapters.github import GitHubClient, GitHubError

__all__ = ["Files", "commit_files", "content_of", "root_commit"]

Files = Mapping[str, str | None]
"""Caminho -> conteúdo; ``None`` remove o arquivo."""


def content_of(found: Any) -> str | None:
    """Texto de um arquivo devolvido pela API de conteúdo."""
    if not isinstance(found, dict) or "content" not in found:
        return None
    return base64.b64decode(found["content"]).decode(errors="replace")


def _entries(
    gh: GitHubClient, repo: str, onto: str, files: Files, only_changed: bool
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for path, text in files.items():
        entry: dict[str, Any] = {"path": path, "mode": "100644", "type": "blob"}
        if text is not None and not only_changed:
            entries.append({**entry, "content": text})
            continue
        current = gh.get(f"{repo}/contents/{path}?ref={onto}")
        if text is None and current is not None:
            entries.append({**entry, "sha": None})
        elif text is not None and content_of(current) != text:
            entries.append({**entry, "content": text})
    return entries


def commit_files(
    gh: GitHubClient, slug: str, onto: str, files: Files, message: str, only_changed: bool = False
) -> str | None:
    """Cria (sem mover branch) o commit filho de ``onto`` com os arquivos; devolve o SHA.

    Com ``only_changed``, grava só o que difere de ``onto``; ``None`` se nada difere.
    """
    repo = f"/repos/{slug}"
    entries = _entries(gh, repo, onto, files, only_changed)
    if only_changed and not entries:
        return None
    base = gh.get(f"{repo}/git/commits/{onto}")
    if not isinstance(base, dict):
        msg = f"commit {onto[:7]} não encontrado em {slug}"
        raise GitHubError(msg)
    tree = str(base["tree"]["sha"])
    if entries:  # a API recusa árvore sem entradas
        tree = str(
            gh.call("POST", f"{repo}/git/trees", {"base_tree": tree, "tree": entries})["sha"]
        )
    body = {"message": message, "tree": tree, "parents": [onto]}
    return str(gh.call("POST", f"{repo}/git/commits", body)["sha"])


def root_commit(
    gh: GitHubClient,
    slug: str,
    files: Mapping[str, str],
    message: str,
    parents: tuple[str, ...] = (),
) -> str:
    """Commit com exatamente estes arquivos (sem ``base_tree``); sem pai por padrão, como o
    primeiro commit de um repositório. Devolve o SHA e não move branch.

    A Git Data API recusa escrever num repositório vazio (409): quem chama inicializa o
    repositório antes (ex.: um arquivo pela API de conteúdo).
    """
    repo = f"/repos/{slug}"
    entries = [
        {"path": path, "mode": "100644", "type": "blob", "content": text}
        for path, text in sorted(files.items())
    ]
    tree = str(gh.call("POST", f"{repo}/git/trees", {"tree": entries})["sha"])
    body = {"message": message, "tree": tree, "parents": list(parents)}
    return str(gh.call("POST", f"{repo}/git/commits", body)["sha"])
