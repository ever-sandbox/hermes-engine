"""Repositório de exemplo ``acme/loja``: um bounded context com dois targets pequenos.

Os callers, o ``hermes.yml`` mínimo, os waivers e as bases do Kustomize são os que o
``hermes init`` gera; por cima vai o ``hermes.yml`` do cenário.
"""

import subprocess
import sys
from pathlib import Path

from tests.e2e.lab.containers import BUSYBOX
from tests.e2e.lab.hub import REPO
from tests.e2e.lab.workflow import ENGINE, engine_ref

API, WEB = "loja-api", "loja-web"
PATHS = {API: "apps/backend/loja/api", WEB: "apps/frontend/loja/web"}
OK = "ok"
ORG = """version: 1
engine: {{repo: {engine}, ref: {ref}}}
registry: {registry}
aprovadores_padrao: [bia]
seguranca: {{nivel_minimo: wood, modo_minimo: observe}}
governanca:
  repositorios: [loja]
  aprovacoes_minimas: 0
  fila_de_merge: true
{extra}"""
HERMES = """version: 2
produto: loja
ciclo:
  canais: [pull_request, merge_main, hotfix_pr, rollback_pr]
  ambientes:
    - {{nome: dev, automatico: true, smoke: true}}
    - {{nome: homolog, promove_de: dev, smoke: true}}
    - {{nome: prod, promove_de: homolog, producao: true, aprovadores: [bia, caio], aceite: [caio]}}
  hotfix: {{declarantes: [dora], aprovadores: [bia], posmortem_horas: 48, exigir_incidente: true}}
  linhas_de_manutencao: {lines}
seguranca: {{nivel: silver, modo: block}}
alvos:
  smoke:
    loja-api: {{porta: 8080, contem: ok}}
    loja-web: {{porta: 8080, contem: ok}}
engine: {{ref: {ref}}}
"""
_DOCKERFILE = """FROM {base}
USER 65532
COPY {path}/www /www
EXPOSE 8080
CMD ["httpd", "-f", "-p", "8080", "-h", "/www"]
"""
_PACKAGE = (
    '{{"name": "{name}", "version": "0.0.0", "private": true, "scripts": {{"build": "true"}}}}\n'
)
_LOCK = (
    '{{"name": "{name}", "version": "0.0.0", "lockfileVersion": 3, "requires": true, '
    '"packages": {{"": {{"name": "{name}", "version": "0.0.0"}}}}}}\n'
)


def org_text(registry: str, extra: str = "") -> str:
    """hermes-org.yml; ``extra`` são linhas de ``governanca`` (com dois espaços)."""
    return ORG.format(engine=ENGINE, ref=engine_ref(), registry=registry, extra=extra)


def hermes_text(lines: bool = False) -> str:
    return HERMES.format(ref=engine_ref(), lines=str(lines).lower())


def code(target: str, version: str, health: str = OK) -> dict[str, str | None]:
    """Mudança de código do target: ``health`` diferente de ``ok`` reprova no smoke."""
    www = f"{PATHS[target]}/www"
    return {f"{www}/health": f"{health} {version}\n"}


def _sources() -> dict[str, str]:
    files: dict[str, str] = {"README.md": "# loja\n"}
    for target, path in PATHS.items():
        files[f"{path}/angular.json"] = "{}\n"
        files[f"{path}/package.json"] = _PACKAGE.format(name=target)
        files[f"{path}/package-lock.json"] = _LOCK.format(name=target)
        files[f"{path}/Dockerfile"] = _DOCKERFILE.format(base=BUSYBOX, path=path)
        files |= {p: t or "" for p, t in code(target, "v0").items()}
    return files


def first_files(work: Path, registry: str, lines: bool) -> dict[str, str]:
    """Arquivos do primeiro commit (``hermes init`` de verdade numa pasta)."""
    for path, text in _sources().items():
        target = work / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    command = [sys.executable, "-m", "hermes.entrypoints.cli", "init", "--repo", str(work)]
    command += ["--produto", REPO.split("/")[1], "--engine-repo", ENGINE, "--sem-modo-dev"]
    command += ["--engine-ref", engine_ref(), "--registry", registry, "--repositorio", REPO]
    subprocess.run(command, check=True, capture_output=True)
    (work / "hermes.yml").write_text(hermes_text(lines))
    if lines:
        caller = work / ".github/workflows/hermes.yml"
        text = caller.read_text()
        assert "branches: [main]" in text
        caller.write_text(text.replace("branches: [main]", "branches: [main, 'release/**']", 1))
    found = (p for p in sorted(work.rglob("*")) if p.is_file() and ".git/" not in str(p))
    return {str(p.relative_to(work)): p.read_text() for p in found}
