"""Assinatura de imagens: cosign keyless com o OIDC do GitHub Actions (ADR 0011).

Quem assina é o workflow reutilizável do engine (``ci.yml`` numa tag ``hermes/v*``), em push
confiável. Verificar = exigir que a assinatura venha desse workflow, num push da branch padrão do
repositório que construiu a imagem (ou da linha de manutenção registrada para o digest, ADR 0026).
Assim, só imagem construída pelo Hermes entra num ambiente (ADR 0027).
"""

import re
from dataclasses import dataclass

from hermes.domain.engine_ref import ENGINE_REF_BODY

__all__ = [
    "COSIGN_IMAGE",
    "HASH_ANNOTATION",
    "OIDC_ISSUER",
    "REPO_ANNOTATION",
    "TARGET_ANNOTATION",
    "ImageBinding",
    "SignerIdentity",
    "sign_args",
    "verify_args",
]

COSIGN_IMAGE = "ghcr.io/sigstore/cosign/cosign:v2.4.1"
OIDC_ISSUER = "https://token.actions.githubusercontent.com"
REPO_ANNOTATION = "hermes.repo"
TARGET_ANNOTATION = "hermes.target"
HASH_ANNOTATION = "hermes.hash"


@dataclass(frozen=True)
class SignerIdentity:
    """Quem pode assinar: o workflow do engine, rodando para o repositório ``repo``."""

    engine_repo: str
    repo: str
    default_branch: str = "main"

    def identity_regexp(self) -> str:
        """SAN do certificado: o workflow reutilizável do engine numa tag de release."""
        workflow = re.escape(f"{self.engine_repo}/.github/workflows/ci.yml")
        return f"^https://github\\.com/{workflow}@refs/tags/{ENGINE_REF_BODY}$"


@dataclass(frozen=True)
class ImageBinding:
    """O que a assinatura diz da imagem além de quem assinou: o target e o hash do conteúdo que a
    main construiu. Só uma assinatura com o vínculo deixa a imagem ser reaproveitada (ADR 0029)."""

    target: str
    content_hash: str

    def args(self) -> tuple[str, ...]:
        """Anotações da assinatura (as mesmas para assinar e verificar)."""
        pairs = ((TARGET_ANNOTATION, self.target), (HASH_ANNOTATION, self.content_hash))
        return tuple(a for key, value in pairs for a in ("-a", f"{key}={value}"))


def sign_args(
    ref: str, identity: SignerIdentity, binding: ImageBinding | None = None
) -> tuple[str, ...]:
    """Argumentos do ``cosign sign`` (imagem por digest, sem prompt)."""
    extra = binding.args() if binding else ()
    return ("sign", "--yes", "-a", f"{REPO_ANNOTATION}={identity.repo}", *extra, ref)


def verify_args(
    ref: str,
    identity: SignerIdentity,
    branch: str | None = None,
    binding: ImageBinding | None = None,
) -> tuple[str, ...]:
    """Argumentos do ``cosign verify``: identidade do engine, emissor do GitHub, repositório e
    push na branch (padrão: a branch padrão do repositório) e, se pedido, o vínculo."""
    return (
        "verify",
        "--certificate-identity-regexp",
        identity.identity_regexp(),
        "--certificate-oidc-issuer",
        OIDC_ISSUER,
        "--certificate-github-workflow-repository",
        identity.repo,
        "--certificate-github-workflow-ref",
        f"refs/heads/{branch or identity.default_branch}",
        "--certificate-github-workflow-trigger",
        "push",
        "-a",
        f"{REPO_ANNOTATION}={identity.repo}",
        *(binding.args() if binding else ()),
        ref,
    )
