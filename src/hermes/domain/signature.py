"""Assinatura de imagens: cosign keyless com o OIDC do GitHub Actions (ADR 0011).

Quem assina é o workflow reutilizável do engine (``ci.yml`` numa tag ``hermes/v*``), em push
confiável. Verificar = exigir que a assinatura venha desse workflow, para o repositório que
construiu a imagem. Assim, só imagem construída pelo Hermes entra num ambiente.
"""

import re
from dataclasses import dataclass

__all__ = [
    "COSIGN_IMAGE",
    "OIDC_ISSUER",
    "REPO_ANNOTATION",
    "SignerIdentity",
    "sign_args",
    "verify_args",
]

COSIGN_IMAGE = "ghcr.io/sigstore/cosign/cosign:v2.4.1"
OIDC_ISSUER = "https://token.actions.githubusercontent.com"
REPO_ANNOTATION = "hermes.repo"


@dataclass(frozen=True)
class SignerIdentity:
    """Quem pode assinar: o workflow do engine, rodando para o repositório ``repo``."""

    engine_repo: str
    repo: str

    def identity_regexp(self) -> str:
        """SAN do certificado: o workflow reutilizável do engine numa tag de release."""
        workflow = re.escape(f"{self.engine_repo}/.github/workflows/ci.yml")
        return f"^https://github\\.com/{workflow}@refs/tags/hermes/v"


def sign_args(ref: str, identity: SignerIdentity) -> tuple[str, ...]:
    """Argumentos do ``cosign sign`` (imagem por digest, sem prompt)."""
    return ("sign", "--yes", "-a", f"{REPO_ANNOTATION}={identity.repo}", ref)


def verify_args(ref: str, identity: SignerIdentity) -> tuple[str, ...]:
    """Argumentos do ``cosign verify``: identidade do engine, emissor do GitHub e repositório."""
    return (
        "verify",
        "--certificate-identity-regexp",
        identity.identity_regexp(),
        "--certificate-oidc-issuer",
        OIDC_ISSUER,
        "--certificate-github-workflow-repository",
        identity.repo,
        "-a",
        f"{REPO_ANNOTATION}={identity.repo}",
        ref,
    )
