"""Caso de uso ``hermes novo``: a árvore de arquivos de um repositório novo, montada em memória.

Puro (só lê os templates empacotados): recebe o pedido validado e o contexto da org e devolve
``caminho → conteúdo``. Antes de devolver, confere o resultado como o CI do repositório novo vai
conferir: ``hermes.yml`` contra o contrato, targets descobertos com os IDs pedidos, base do
Kustomize de todo target implantável. Quem escreve (disco ou GitHub) é o comando.
"""

import json
import posixpath
from collections.abc import Mapping

from hermes.adapters.worktree import read_template
from hermes.adapters.yaml_loader import load_all_yaml, parse_contract
from hermes.contracts.new_repo import NewRepoSpec
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.config_check import base_file, targets_without_base
from hermes.domain.levels import GateMode, SecurityLevel
from hermes.domain.new_repo import PlannedTarget, codeowners
from hermes.domain.overlay_images import migration_image
from hermes.domain.promotion import overlay_path
from hermes.domain.recipes import repo_image_path
from hermes.domain.targets import discover_targets
from hermes.services.new_repo_ai import ai_files
from hermes.services.new_repo_context import NewRepoContext, owners_of
from hermes.services.new_repo_local import local_files
from hermes.services.new_repo_stacks import stack_files
from hermes.services.scaffold import InitOptions, fill_template, render_files
from hermes.services.snapshot import CONFIG_FILE

__all__ = ["ENVIRONMENTS", "NewRepoContext", "build_tree", "check_tree", "owners_of"]

ENVIRONMENTS = ("dev", "homolog", "prod")
PRODUCTION_ENV = "prod"
"""Ambientes do ``hermes.yml`` gerado (o ciclo padrão do ``hermes init``)."""
LIQUIBASE_COMPONENT = "infra/kubernetes/components/liquibase"
_COMPONENT_FILES = ("kustomization.yaml", "job-presync.yaml", "job-postsync.yaml", "versao.yaml")


def _hermes_blocks(spec: NewRepoSpec, ctx: NewRepoContext, targets: list[PlannedTarget]) -> str:
    smoke = "".join(
        f"    {t.id}: {{porta: {t.porta}, caminho: /health, contem: ok}}\n" for t in targets
    )
    blocks = (
        "# Smoke (ADR 0010): depois de cada promoção para ambiente com smoke, o Hermes chama\n"
        "# http://<target>:<porta>/health e espera 'ok' na resposta.\n"
        f"alvos:\n  smoke:\n{smoke}\n"
    )
    if any(t.banco for t in targets):
        blocks += (
            "# Migrações de banco (ADR 0037): o Argo CD roda o Liquibase num Job PreSync antes da\n"
            "# aplicação. imagem_base é o FROM da imagem de migração\n"
            "# <registry>/<repositório>/<target>-banco.\n"
            f"banco:\n  modo: aplicar\n  imagem_base: {ctx.liquibase_image}\n\n"
        )
    if spec.fila_de_merge is not None:
        blocks += (
            "# Fila de merge no ruleset hermes-main (ADR 0040): o GitHub testa 'main atual + PR'\n"
            "# antes do merge. Troque aqui para ligar ou desligar; vale na próxima governança da\n"
            "# org (todo dia, ou o workflow hermes-governanca do .github à mão).\n"
            f"fila_de_merge: {'true' if spec.fila_de_merge else 'false'}\n\n"
        )
    return blocks


def _hermes_files(
    spec: NewRepoSpec, ctx: NewRepoContext, targets: list[PlannedTarget]
) -> dict[str, str]:
    options = InitOptions(
        produto=spec.produto,
        engine_repo=ctx.engine_repo,
        engine_ref=ctx.engine_ref,
        nivel=SecurityLevel(spec.seguranca.nivel),
        modo=GateMode(spec.seguranca.modo),
        registry=ctx.registry,
        blocos=_hermes_blocks(spec, ctx, targets),
    )
    return render_files(options)


def _overlay(target: PlannedTarget) -> str:
    lines = [
        "apiVersion: kustomize.config.k8s.io/v1beta1",
        "kind: Kustomization",
        "# images: é gravado pela promoção do Hermes (digest). Não edite à mão.",
        "resources:",
        "  - ../../base",
    ]
    if target.banco:
        lines += ["  - banco.yaml", "components:", "  - ../../../../components/liquibase"]
    return "\n".join(lines) + "\n"


def _infra_files(
    spec: NewRepoSpec, ctx: NewRepoContext, targets: list[PlannedTarget]
) -> dict[str, str]:
    files: dict[str, str] = {}
    root = posixpath.join(ctx.registry, repo_image_path(spec.nome))
    for target in targets:
        values = {
            "ALVO": target.id,
            "IMAGEM": posixpath.join(root, target.id),
            "IMAGEM_BANCO": migration_image(posixpath.join(root, target.id)),
            "PORTA": str(target.porta),
        }
        base = posixpath.dirname(base_file(target.id))
        for name in ("kustomization", "deployment", "service"):
            template = read_template(f"novo/base-{name}.yaml.tmpl")
            files[f"{base}/{name}.yaml"] = fill_template(template, values)
        # Sem overlay de produção: ele renderizaria a imagem sem digest (CFG011). A primeira
        # promoção para prod cria o overlay já com o digest (``resources: [../../base]``).
        for env in (e for e in ENVIRONMENTS if e != PRODUCTION_ENV):
            path = overlay_path(target.id, env)
            files[path] = _overlay(target)
            if target.banco:
                env_values = {**values, "AMBIENTE": env}
                banco = fill_template(read_template("novo/banco.yaml.tmpl"), env_values)
                files[posixpath.join(posixpath.dirname(path), "banco.yaml")] = banco
        if target.banco:
            changelog = read_template("novo/changelog-master.xml.tmpl")
            path = f"infra/database/liquibase/{target.id}/changelog-master.xml"
            files[path] = fill_template(changelog, values)
    if any(t.banco for t in targets):
        for name in _COMPONENT_FILES:
            files[f"{LIQUIBASE_COMPONENT}/{name}"] = read_template(f"novo/liquibase/{name}.tmpl")
    return files


def build_tree(spec: NewRepoSpec, ctx: NewRepoContext) -> dict[str, str]:
    """Todos os arquivos do repositório novo, já conferidos (``ValueError`` se algo não fecha)."""
    targets = list(spec.planned_targets())
    owners = owners_of(spec, ctx)
    monorepo = spec.tipo == "monorepo"
    banco = any(t.banco for t in targets)
    tree: dict[str, str] = {}
    tree.update(_hermes_files(spec, ctx, targets))
    tree.update(_infra_files(spec, ctx, targets))
    tree[".github/CODEOWNERS"] = codeowners(owners, monorepo, banco)
    for target in targets:
        tree.update(stack_files(spec, target))
    tree.update(local_files(spec, ctx, targets, owners))
    tree.update(ai_files(spec, ctx, targets, owners))
    tree = dict(sorted(tree.items()))
    check_tree(spec, tree)
    return tree


def check_tree(spec: NewRepoSpec, tree: Mapping[str, str]) -> None:
    """Confere a árvore como o CI do repositório novo vai conferir."""
    parse_contract(tree[CONFIG_FILE], CONFIG_FILE, HermesRepoConfig)
    found = discover_targets(tree)
    wanted = {t.id: t for t in spec.planned_targets()}
    if {t.id for t in found} != set(wanted):
        msg = f"targets descobertos {sorted(t.id for t in found)} != pedidos {sorted(wanted)}"
        raise ValueError(msg)
    for target in found:
        if target.stack is not wanted[target.id].stack or target.path != wanted[target.id].path:
            msg = f"target {target.id}: descoberto como {target.stack} em {target.path or '.'}"
            raise ValueError(msg)
    deployable = [t.id for t in found if t.dockerfile in tree]
    missing = targets_without_base(deployable, tree)
    if missing or len(deployable) != len(found):
        msg = f"targets sem Dockerfile ou sem base do Kustomize: {missing or 'Dockerfile'}"
        raise ValueError(msg)
    for path, content in tree.items():
        if path.endswith((".yaml", ".yml")):
            load_all_yaml(content, path)
        elif path.endswith(".json"):
            json.loads(content)
