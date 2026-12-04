"""Contêineres do laboratório: registry com senha, espelho de imagens e o engine do Dagger.

Tudo nasce numa rede própria com nomes aleatórios e some no fim. O engine do Dagger é só deste
laboratório: a configuração dele (registry sem TLS, espelho) não passa pelo código do Hermes nem
por variável que o Hermes leia.

O registry é acessado pelo IP da rede (RFC 1918): é assim que o crane e o cosign, sem opção
nenhuma, aceitam HTTP.
"""

import base64
import json
import os
import secrets
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path

REGISTRY_IMAGE = (
    "docker.io/library/registry"
    "@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373"
)
DAGGER_IMAGE = f"registry.dagger.io/engine:v{version('dagger-io')}"  # a do SDK, sempre
BUSYBOX = (
    "public.ecr.aws/docker/library/busybox"
    "@sha256:a7dbc319b1438115a207e11930dc4bb3e643dcb3ec0bdd694bb36cd8fad289ec"
)
ADMIN = ("e2e-admin", "e2e-admin-senha")
MIRROR = "mirror.e2e.local:5000"
_SNAPSHOTS = "/snapshots"


class LabError(Exception):
    """O laboratório não subiu (falta ferramenta, imagem ou porta)."""


def container_cli() -> str:
    """``docker`` ou ``podman``, o que houver (``E2E_CONTAINER_CLI`` força um)."""
    wanted = os.environ.get("E2E_CONTAINER_CLI")
    for name in [wanted] if wanted else ["docker", "podman"]:
        if name and shutil.which(name):
            return name
    msg = "E2E precisa de docker ou podman"
    raise LabError(msg)


def run(*args: str, stdin: bytes | None = None, ok: bool = True) -> str:
    """Processo externo; falha vira ``LabError`` com a saída."""
    done = subprocess.run(list(args), input=stdin, capture_output=True, check=False)
    text = done.stdout.decode(errors="replace")
    if ok and done.returncode != 0:
        msg = f"{' '.join(args)}: {text}{done.stderr.decode(errors='replace')}"
        raise LabError(msg)
    return text.strip()


def _bcrypt(password: str) -> str:
    import bcrypt  # noqa: PLC0415 - só o grupo e2e instala

    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=4)).decode()


@dataclass
class Lab:
    """Infraestrutura compartilhada por uma sessão de testes."""

    root: Path
    cli: str = field(default_factory=container_cli)
    name: str = field(default_factory=lambda: f"hermes-e2e-{secrets.token_hex(4)}")
    address: str = ""
    """``<ip>:5000`` do registry, como os contêineres o veem."""
    _ports: dict[str, int] = field(default_factory=dict)
    _hashes: dict[tuple[str, str], str] = field(default_factory=dict)
    _built: list[str] = field(default_factory=list)

    def start(self) -> None:
        """Rede, espelho, registry com senha e engine do Dagger."""
        (self.root / "auth").mkdir(parents=True)
        self.allow({})
        run(self.cli, "network", "create", self.name)
        auth = [
            *("-v", f"{self.root / 'auth'}:/auth:ro"),
            *("-e", "REGISTRY_AUTH=htpasswd", "-e", "REGISTRY_AUTH_HTPASSWD_REALM=e2e"),
            *("-e", "REGISTRY_AUTH_HTPASSWD_PATH=/auth/htpasswd"),
            # Sem cache em memória: o laboratório troca os dados por baixo entre cenários.
            *("-e", "REGISTRY_STORAGE_CACHE_BLOBDESCRIPTOR="),
            *("-e", "REGISTRY_STORAGE_DELETE_ENABLED=true"),
        ]
        self._container("registry", auth, REGISTRY_IMAGE)
        self._container("mirror", ["--network-alias", "mirror.e2e.local"], REGISTRY_IMAGE)
        ip = "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}"
        self.address = run(self.cli, "inspect", f"{self.name}-registry", "--format", ip) + ":5000"
        self._dagger()

    def _container(self, kind: str, options: list[str], image: str) -> None:
        name = f"{self.name}-{kind}"
        publish = ["-p", "127.0.0.1::5000"]
        run(
            self.cli, "run", "-d", "--name", name, "--network", self.name, *publish, *options, image
        )
        port = run(self.cli, "port", name, "5000").splitlines()[0].rsplit(":", 1)[1]
        self._ports[kind] = int(port)
        self._wait(int(port))

    def _wait(self, port: int) -> None:
        for _ in range(60):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/v2/", timeout=2)
            except urllib.error.HTTPError:
                return
            except OSError:
                time.sleep(0.5)
            else:
                return
        msg = f"registry na porta {port} não respondeu"
        raise LabError(msg)

    def _dagger(self) -> None:
        folder = self.root / "dagger"
        folder.mkdir()
        registries = {
            self.address: {"http": True},
            MIRROR: {"http": True},
            "ghcr.io": {"mirrors": [MIRROR]},
            "docker.io": {"mirrors": [MIRROR]},
        }
        (folder / "engine.json").write_text(json.dumps({"registries": registries}))
        options = ["--privileged", "-v", f"{folder}:/etc/dagger:ro", "-v", "/var/lib/dagger"]
        name = f"{self.name}-dagger"
        run(self.cli, "run", "-d", "--name", name, "--network", self.name, *options, DAGGER_IMAGE)

    def stop(self) -> None:
        """Remove só o que este laboratório criou."""
        for kind in ("dagger", "registry", "mirror"):
            run(self.cli, "rm", "-f", "-v", f"{self.name}-{kind}", ok=False)
        run(self.cli, "network", "rm", self.name, ok=False)
        for image in self._built:
            run(self.cli, "rmi", image, ok=False)

    def dagger_env(self) -> dict[str, str]:
        """Variáveis do próprio Dagger que apontam para o engine do laboratório."""
        return {
            "_EXPERIMENTAL_DAGGER_RUNNER_HOST": f"docker-container://{self.name}-dagger",
            "_EXPERIMENTAL_DAGGER_CLI_BIN": dagger_cli(),
            "DO_NOT_TRACK": "1",
            "DAGGER_NO_NAG": "1",
            "NO_COLOR": "1",
        }

    def allow(self, users: dict[str, str]) -> None:
        """Só estas credenciais entram no registry (e a do próprio laboratório)."""
        lines = []
        for pair in {**dict([ADMIN]), **users}.items():
            self._hashes.setdefault(pair, _bcrypt(pair[1]))
            lines.append(f"{pair[0]}:{self._hashes[pair]}")
        path = self.root / "auth" / "htpasswd"
        path.write_text("\n".join(lines) + "\n")
        path.chmod(0o644)

    def build(self, name: str, context: Path) -> None:
        """Constrói uma imagem de apoio e a publica no espelho como ``name``."""
        target = f"127.0.0.1:{self._ports['mirror']}/{name}"
        run(self.cli, "build", "-q", "-t", target, str(context))
        insecure = ["--tls-verify=false"] if "podman" in run(self.cli, "--version") else []
        run(self.cli, "push", *insecure, target)
        self._built.append(target)  # removida só no fim: outra sessão pode usar as camadas

    # -------------------------------------------------------------- registry visto de fora

    def request(
        self, method: str, path: str, body: bytes | None = None, media: str = ""
    ) -> tuple[int, dict[str, str], bytes]:
        """Chamada à API do registry com a credencial do laboratório."""
        url = f"http://127.0.0.1:{self._ports['registry']}/v2/{path}"
        basic = base64.b64encode(":".join(ADMIN).encode()).decode()
        accept = "application/vnd.oci.image.manifest.v1+json"
        accept += ", application/vnd.docker.distribution.manifest.v2+json"
        accept += ", application/vnd.oci.image.index.v1+json"
        headers = {"Authorization": f"Basic {basic}", "Accept": accept}
        if media:
            headers["Content-Type"] = media
        request = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=20) as answer:  # noqa: S310
                return answer.status, dict(answer.headers.items()), answer.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers.items()), exc.read()

    def tags(self, image: str) -> set[str]:
        """Etiquetas de ``<org>/<alvo>``."""
        code, _, raw = self.request("GET", f"{image}/tags/list")
        return set(json.loads(raw).get("tags") or []) if code == 200 else set()

    def digest(self, image: str, reference: str) -> str | None:
        """Digest de uma etiqueta, ou ``None``."""
        code, headers, _ = self.request("HEAD", f"{image}/manifests/{reference}")
        return headers.get("Docker-Content-Digest") if code == 200 else None

    def plant(self, image: str, source: str, tag: str) -> None:
        """Grava a etiqueta ``tag`` no manifesto de ``source`` (quem escreve no registry pode)."""
        code, headers, raw = self.request("GET", f"{image}/manifests/{source}")
        assert code == 200, raw
        code, _, raw = self.request("PUT", f"{image}/manifests/{tag}", raw, headers["Content-Type"])
        assert code == 201, raw

    def snapshot(self, name: str) -> None:
        """Guarda os dados do registry."""
        self._sh(
            f"mkdir -p {_SNAPSHOTS} && rm -rf {_SNAPSHOTS}/{name} && "
            f"cp -a /var/lib/registry {_SNAPSHOTS}/{name}"
        )

    def restore(self, name: str) -> None:
        """Volta os dados do registry ao que era em ``snapshot``."""
        self._sh(f"rm -rf /var/lib/registry/* && cp -a {_SNAPSHOTS}/{name}/. /var/lib/registry/")

    def _sh(self, script: str) -> None:
        run(self.cli, "exec", f"{self.name}-registry", "sh", "-c", script)


def dagger_cli() -> str:
    """CLI do Dagger na versão do SDK (o mesmo download que o SDK faz)."""
    from dagger.provisioning._download import Downloader  # noqa: PLC0415

    return Downloader().get_sync()
