"""Certificados do laboratório: o TLS da API falsa e os da assinatura (no lugar do Fulcio).

O certificado da assinatura carrega os mesmos campos que o Fulcio grava para o GitHub Actions
(SAN com o workflow, emissor, repositório, ref e evento). Quem confere é o cosign de verdade, com
os argumentos que o Hermes passa.
"""

import base64
from dataclasses import dataclass
from pathlib import Path

from tests.e2e.lab.containers import run

ISSUER = "https://token.actions.githubusercontent.com"
_OID = "1.3.6.1.4.1.57264.1"


@dataclass(frozen=True)
class Claims:
    """O que o OIDC do Actions diria deste job."""

    workflow: str
    """``<engine>/.github/workflows/ci.yml@refs/tags/hermes/vX.Y.Z``."""
    repository: str
    ref: str
    event: str


def _hex(text: str) -> str:
    return ":".join(f"{b:02x}" for b in text.encode())


@dataclass(frozen=True)
class Authority:
    """Autoridade descartável numa pasta."""

    folder: Path

    @property
    def ca(self) -> Path:
        return self.folder / "ca.pem"

    @property
    def key(self) -> Path:
        """Chave com que todas as assinaturas do laboratório são feitas."""
        return self.folder / "sign.key"

    def create(self) -> "Authority":
        self.folder.mkdir(parents=True)
        self._key(self.folder / "ca.key")
        self._key(self.key)
        run(
            *("openssl", "req", "-x509", "-new", "-key", str(self.folder / "ca.key")),
            *("-days", "2", "-subj", "/O=hermes-e2e/CN=hermes-e2e", "-out", str(self.ca)),
            *("-addext", "keyUsage=critical,keyCertSign,cRLSign"),
        )
        return self

    def _key(self, path: Path) -> None:
        run("openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(path))

    def _issue(self, name: str, key: Path, extensions: list[str]) -> Path:
        cert, config = self.folder / f"{name}.pem", self.folder / f"{name}.cnf"
        csr = self.folder / f"{name}.csr"
        ids = ["subjectKeyIdentifier=hash", "authorityKeyIdentifier=keyid"]
        lines = ["[e]", "basicConstraints=critical,CA:FALSE", *ids, *extensions]
        config.write_text("\n".join(lines))
        run("openssl", "req", "-new", "-key", str(key), "-subj", "/CN=e2e", "-out", str(csr))
        run(
            *("openssl", "x509", "-req", "-in", str(csr), "-CA", str(self.ca), "-days", "2"),
            *("-CAkey", str(self.folder / "ca.key"), "-CAcreateserial", "-out", str(cert)),
            *("-extfile", str(config), "-extensions", "e"),
        )
        return cert

    def server(self, host: str) -> tuple[Path, Path]:
        """(certificado, chave) TLS de ``host``."""
        key = self.folder / f"{host}.key"
        self._key(key)
        return self._issue(host, key, [f"subjectAltName=DNS:{host}"]), key

    def signing_token(self, claims: Claims, name: str) -> str:
        """ "Token OIDC" do job: já é o certificado que o Fulcio emitiria para ele."""
        values = {1: ISSUER, 2: claims.event, 5: claims.repository, 6: claims.ref}
        cert = self._issue(
            f"job-{name}",
            self.key,
            [
                "keyUsage=critical,digitalSignature",
                "extendedKeyUsage=codeSigning",
                f"subjectAltName=critical,URI:https://github.com/{claims.workflow}",
                *(f"{_OID}.{n}=DER:{_hex(v)}" for n, v in values.items()),
            ],
        )
        return base64.b64encode(cert.read_bytes()).decode()
