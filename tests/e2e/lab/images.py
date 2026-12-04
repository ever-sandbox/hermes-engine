"""Imagens de apoio servidas pelo espelho no lugar das de mesmo nome.

- ``cosign``: o binário oficial, do próprio contêiner oficial. Os argumentos do Hermes passam
  intactos; o invólucro só troca quem emite o certificado (autoridade local em vez do Fulcio) e
  dispensa o registro público (Rekor), que assinatura de teste não deve sujar.
- ``semgrep`` e ``trivy``: imitação (relatório vazio). Dependem de regras e bancos baixados na
  hora; aqui só se exercita o caminho do gate, não o scanner.
"""

import shutil
from pathlib import Path

from hermes.domain.levels import Gate
from hermes.domain.recipes import GATE_RECIPES
from hermes.domain.signature import COSIGN_IMAGE
from tests.e2e.lab.containers import BUSYBOX, Lab
from tests.e2e.lab.pki import Authority

_COSIGN = """#!/bin/sh
set -eu
command="$1"
shift
case "$command" in
sign)
  if [ -z "${ACTIONS_ID_TOKEN_REQUEST_TOKEN:-}" ]; then
    echo "Error: getting ID token: no OIDC in this job" >&2
    exit 1
  fi
  printf %s "$ACTIONS_ID_TOKEN_REQUEST_TOKEN" | base64 -d > /tmp/cert.pem
  export COSIGN_PASSWORD=
  exec cosign sign --key /e2e/leaf.key --certificate /tmp/cert.pem \\
    --certificate-chain /e2e/ca.pem --tlog-upload=false "$@"
  ;;
verify)
  exec cosign verify --ca-roots /e2e/ca.pem --insecure-ignore-sct --insecure-ignore-tlog "$@"
  ;;
esac
echo "comando inesperado: $command" >&2
exit 64
"""

_COSIGN_DOCKERFILE = f"""FROM {COSIGN_IMAGE} AS cosign
FROM {BUSYBOX}
COPY --from=cosign /ko-app/cosign /bin/cosign
COPY --from=cosign /etc/ssl /etc/ssl
COPY shim /bin/shim
COPY ca.pem sign.key /e2e/
RUN COSIGN_PASSWORD= cosign import-key-pair --key /e2e/sign.key --output-key-prefix /e2e/leaf \\
  && chmod 644 /e2e/* && chmod 755 /bin/shim
USER 65532
ENV HOME=/home/nonroot
ENTRYPOINT ["/bin/shim"]
"""

_SCANNER = """#!/bin/sh
# Imitação: grava um relatório vazio onde o Hermes pediu.
previous=""
for word in "$@"; do
  [ "$previous" = "--output" ] && echo '{report}' > "$word"
  previous="$word"
done
echo "sem achados (imitação do laboratório)"
"""


def _context(root: Path, name: str, files: dict[str, str]) -> Path:
    folder = root / "images" / name
    folder.mkdir(parents=True)
    for path, text in files.items():
        (folder / path).write_text(text)
    return folder


def _scanner(lab: Lab, gate: Gate, program: str, report: str) -> None:
    image = GATE_RECIPES[gate].image
    script = _SCANNER.replace("{report}", report)
    dockerfile = f"FROM {BUSYBOX}\nCOPY {program} /bin/{program}\nRUN chmod 755 /bin/{program}\n"
    context = _context(lab.root, program, {program: script, "Dockerfile": dockerfile})
    lab.build(image.removeprefix("docker.io/"), context)


def publish(lab: Lab, authority: Authority) -> None:
    """Publica as imagens de apoio no espelho."""
    files = {"shim": _COSIGN, "Dockerfile": _COSIGN_DOCKERFILE}
    context = _context(lab.root, "cosign", files)
    for path in (authority.ca, authority.key):
        copied = context / path.name
        shutil.copy(path, copied)
        copied.chmod(0o644)
    lab.build(COSIGN_IMAGE.removeprefix("ghcr.io/"), context)
    _scanner(lab, Gate.SAST, "semgrep", '{"results": []}')
    _scanner(lab, Gate.VULNERABILITY, "trivy", '{"Results": []}')
