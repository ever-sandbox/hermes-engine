"""Em que repositório (e branch padrão) o comando age: o do Actions ou, local, o do clone."""

import argparse
import os

from hermes.adapters.git import GitRepo
from hermes.domain.repo_slug import slug_from_remote

__all__ = ["base_branch", "repo_slug"]


def repo_slug(args: argparse.Namespace) -> str:
    """``GITHUB_REPOSITORY`` ou o remote ``origin`` do clone; sem nenhum, erro de config."""
    given = os.environ.get("GITHUB_REPOSITORY")
    if given:
        return given
    url = GitRepo(args.repo).remote_url("origin")
    found = slug_from_remote(url) if url else None
    if found is None:
        # O endereço pode levar credencial: não vai para a mensagem.
        why = "não é do github.com" if url else "não existe"
        msg = (
            f"não sei em qual repositório agir: o remote origin {why}. Rode dentro do clone "
            "(--repo DIR) ou defina GITHUB_REPOSITORY=owner/nome"
        )
        raise ValueError(msg)
    return found


def base_branch(args: argparse.Namespace) -> str:
    """Branch padrão: a do evento no Actions; local, a que o clone conhece de ``origin``."""
    return os.environ.get("GITHUB_REF_NAME") or GitRepo(args.repo).remote_head("origin") or "main"
