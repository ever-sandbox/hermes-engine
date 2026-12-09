"""Caso de uso ``hermes init``: prepara um repositório para o Hermes, sem sobrescrever nada."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from hermes.adapters.worktree import Worktree, read_template
from hermes.adapters.yaml_loader import parse_contract
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.config_check import base_file
from hermes.domain.levels import GateMode, SecurityLevel
from hermes.domain.recipes import image_name
from hermes.domain.targets import Target, discover_targets
from hermes.services.snapshot import CONFIG_FILE

__all__ = [
    "BREAK_GLASS_CALLER_FILE",
    "CALLER_FILE",
    "CALLER_FILES",
    "PROMOTE_CALLER_FILE",
    "InitOptions",
    "InitResult",
    "base_files",
    "fill_template",
    "render_files",
    "scaffold",
]

CALLER_FILE = ".github/workflows/hermes.yml"
PROMOTE_CALLER_FILE = ".github/workflows/hermes-promover.yml"
ROLLBACK_CALLER_FILE = ".github/workflows/hermes-rollback.yml"
CALLER_FILES = (CALLER_FILE, ROLLBACK_CALLER_FILE, PROMOTE_CALLER_FILE)
BREAK_GLASS_CALLER_FILE = ".github/workflows/hermes-quebra-vidro.yml"
"""Caller do quebra-vidro (ADR 0036): à parte, é o único que concede ``issues: write``."""
_FILES: Mapping[str, str] = {
    CONFIG_FILE: "hermes.yml.tmpl",
    ".hermes/waivers.yml": "waivers.yml.tmpl",
    CALLER_FILE: "caller.yml.tmpl",
    ROLLBACK_CALLER_FILE: "rollback-caller.yml.tmpl",
    PROMOTE_CALLER_FILE: "promote-caller.yml.tmpl",
    BREAK_GLASS_CALLER_FILE: "quebra-vidro-caller.yml.tmpl",
}


@dataclass(frozen=True)
class InitOptions:
    """Parâmetros do scaffolding. ``engine_repo`` vem do hermes-org.yml ou de flag."""

    produto: str
    engine_repo: str
    engine_ref: str
    nivel: SecurityLevel = SecurityLevel.BRONZE
    modo: GateMode = GateMode.OBSERVE
    registry: str | None = None
    """Raiz das imagens (hermes-org.yml). Sem ela, a base do Kustomize não é gerada."""
    dev_until: date | None = None
    """Projeto nasce em modo desenvolvimento até esta data (ADR 0022); ``None`` = sem o modo."""
    blocos: str = ""
    """Blocos extras do hermes.yml (``alvos``, ``banco``), antes de ``engine:``. O ``hermes novo``
    usa; o ``hermes init`` deixa vazio."""
    repo: str = ""
    """Nome do repositório: a imagem do target é ``<registry>/<repo>/<target>`` (ADR 0039)."""


@dataclass(frozen=True)
class InitResult:
    """O que foi (ou seria, em dry-run) criado, o que já existia e avisos."""

    created: tuple[str, ...]
    kept: tuple[str, ...]
    notes: tuple[str, ...] = ()


def fill_template(template: str, values: Mapping[str, str]) -> str:
    """Troca cada ``@@CHAVE@@``; sobrou variável sem valor, é erro (template e código divergem)."""
    for key, value in values.items():
        template = template.replace(f"@@{key}@@", value)
    leftover = re.search(r"@@[A-Z_]+@@", template)
    if leftover:
        msg = f"template com variável sem valor: {leftover.group()}"
        raise ValueError(msg)
    return template


def _dev_block(until: date | None) -> str:
    if until is None:
        return ""
    return (
        "\n# Modo desenvolvimento (ADR 0022): o autor pode aprovar a própria ida para\n"
        "# produção com a etiqueta hermes:aprovado. Vale só se a org permitir\n"
        "# (governanca.modo_dev_no_repo) e até a data. Para sair, apague este bloco num PR.\n"
        f"modo_dev:\n  expira: {until.isoformat()}\n  motivo: projeto novo em adoção do Hermes\n"
    )


def render_files(options: InitOptions) -> dict[str, str]:
    """Conteúdo de cada arquivo. O hermes.yml gerado é validado contra o contrato."""
    values = {
        "PRODUTO": options.produto,
        "ENGINE_REPO": options.engine_repo,
        "ENGINE_REF": options.engine_ref,
        "NIVEL": options.nivel.value,
        "MODO": options.modo.value,
        "MODO_DEV": _dev_block(options.dev_until),
        "BLOCOS": options.blocos,
    }
    rendered = {path: fill_template(read_template(tmpl), values) for path, tmpl in _FILES.items()}
    parse_contract(rendered[CONFIG_FILE], CONFIG_FILE, HermesRepoConfig)
    return rendered


def base_files(options: InitOptions, targets: list[Target]) -> dict[str, str]:
    """Base do Kustomize (kustomization + Deployment) de cada target implantável."""
    if options.registry is None or not options.repo:
        return {}
    files: dict[str, str] = {}
    for target in targets:
        values = {
            "ALVO": target.id,
            "IMAGEM": image_name(options.registry, options.repo, target),
        }
        path = base_file(target.id)
        files[path] = fill_template(read_template("base-kustomization.yaml.tmpl"), values)
        files[path.replace("kustomization.yaml", "deployment.yaml")] = fill_template(
            read_template("base-deployment.yaml.tmpl"), values
        )
    return files


def scaffold(tree: Worktree, options: InitOptions, dry_run: bool) -> InitResult:
    """Cria só os arquivos que faltam (idempotente). Em dry-run, não escreve nada."""
    files = tree.list_files()
    deployable = [t for t in discover_targets(files) if t.dockerfile in set(files)]
    created: list[str] = []
    kept: list[str] = []
    rendered = {**render_files(options), **base_files(options, deployable)}
    for path, content in rendered.items():
        if tree.exists(path):
            kept.append(path)
        elif dry_run or tree.write_new(path, content):
            created.append(path)
    notes: tuple[str, ...] = ()
    if deployable and options.registry is None:
        notes = ("sem registry (--registry ou --org): base do Kustomize não gerada",)
    return InitResult(tuple(created), tuple(kept), notes)
