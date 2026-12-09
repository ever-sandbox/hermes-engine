"""Arquivos da raiz do ``hermes novo``: experiência local, catálogo, Dependabot e documentação."""

import json
from collections.abc import Sequence

from hermes.adapters.worktree import read_template
from hermes.contracts.new_repo import NewRepoSpec
from hermes.domain.new_repo import Owners, PlannedTarget, stacks_of
from hermes.domain.targets import Stack
from hermes.services.new_repo_context import NewRepoContext
from hermes.services.scaffold import fill_template

__all__ = ["local_files", "targets_table", "tipo_texto"]

Targets = Sequence[PlannedTarget]
POSTGRES_IMAGE = "docker.io/library/postgres:17.7-alpine"
_STACK_NAMES = {Stack.DOTNET: ".NET 8", Stack.JAVA: "Java 21 (Maven)", Stack.ANGULAR: "Angular"}
_TOOLS = {Stack.DOTNET: ".NET SDK 8", Stack.JAVA: "JDK 21 e Maven", Stack.ANGULAR: "Node.js 22"}
_ECOSYSTEM = {Stack.DOTNET: "nuget", Stack.JAVA: "maven", Stack.ANGULAR: "npm"}
_FEATURES = {
    Stack.DOTNET: ("ghcr.io/devcontainers/features/dotnet:2", {"version": "8.0"}),
    Stack.JAVA: (
        "ghcr.io/devcontainers/features/java:1",
        {"version": "21", "installMaven": "true"},
    ),
    Stack.ANGULAR: ("ghcr.io/devcontainers/features/node:1", {"version": "22"}),
}
_EXTENSIONS = {
    Stack.DOTNET: ["ms-dotnettools.csdevkit"],
    Stack.JAVA: ["vscjava.vscode-java-pack"],
    Stack.ANGULAR: ["angular.ng-template"],
}


def tipo_texto(spec: NewRepoSpec) -> str:
    """Como o README e o AGENTS.md chamam o tipo do repositório."""
    return "monorepo de produto" if spec.tipo == "monorepo" else "single repo (um target na raiz)"


def targets_table(targets: Targets) -> str:
    """Tabela Markdown dos targets (README e AGENTS.md)."""
    rows = ["| Target (ID) | Caminho | Stack | Porta | Banco |", "|---|---|---|---|---|"]
    for t in targets:
        banco = f"`infra/database/liquibase/{t.id}/`" if t.banco else "não"
        path = f"`{t.path}/`" if t.path else "raiz"
        rows.append(f"| `{t.id}` | {path} | {_STACK_NAMES[t.stack]} | {t.porta} | {banco} |")
    return "\n".join(rows)


def _compose(ctx: NewRepoContext, targets: Targets) -> str:
    lines = [
        "# Stack local (make local-up). Só para desenvolvimento: dados descartáveis e sintéticos.",
        "services:",
    ]
    banco = [t for t in targets if t.banco]
    used = {5432} if banco else set()
    for t in targets:
        host = t.porta
        while host in used:  # dois targets na mesma porta: no host, a próxima livre
            host += 1
        used.add(host)
        lines += [
            f"  {t.id}:",
            f"    build: {{context: ., dockerfile: {t.file('Dockerfile')}}}",
            f'    ports: ["{host}:{t.porta}"]',
        ]
    if banco:
        lines += [
            "  postgres:",
            f"    image: {POSTGRES_IMAGE}",
            "    environment:",
            "      POSTGRES_DB: ${POSTGRES_DB}",
            "      POSTGRES_USER: ${POSTGRES_USER}",
            "      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}",
            '    ports: ["5432:5432"]',
            "    volumes: [dados:/var/lib/postgresql/data]",
            "    healthcheck:",
            '      test: ["CMD-SHELL", "pg_isready -U $${POSTGRES_USER}"]',
            "      interval: 5s",
        ]
    for t in banco:
        folder = f"infra/database/liquibase/{t.id}"
        lines += [
            f"  {t.id}-banco:",
            f"    image: {ctx.liquibase_image}",
            "    profiles: [migracao]",
            "    depends_on: {postgres: {condition: service_healthy}}",
            "    environment:",
            "      HERMES_BANCO_MODO: aplicar",
            "      HERMES_VERSAO: local",
            f"      HERMES_BANCO_CHANGELOG: {folder}/changelog-master.xml",
            "      HERMES_BANCO_URL: jdbc:postgresql://postgres:5432/${POSTGRES_DB}",
            "      HERMES_BANCO_USUARIO: ${POSTGRES_USER}",
            "      HERMES_BANCO_SENHA: ${POSTGRES_PASSWORD}",
            f"    volumes: [./{folder}:/workspace/{folder}:ro]",
        ]
    if banco:
        lines += ["volumes:", "  dados: {}"]
    return "\n".join(lines) + "\n"


def _env_example(targets: Targets) -> str:
    text = (
        "# Copie para .env (make local-up faz isso). Só valores locais, nunca credenciais reais.\n"
    )
    if any(t.banco for t in targets):
        text += "POSTGRES_DB=app\nPOSTGRES_USER=app\nPOSTGRES_PASSWORD=somente-local\n"
    return text


def _db_migrate(targets: Targets) -> str:
    banco = [t for t in targets if t.banco]
    if not banco:
        return '\t@echo "Nenhum target com banco. Veja a skill nova-migracao."\n'
    return "".join(f"\t$(COMPOSE) --profile migracao run --rm {t.id}-banco\n" for t in banco)


def _devcontainer(spec: NewRepoSpec, targets: Targets) -> str:
    stacks = stacks_of(targets)
    features: dict[str, object] = {
        "ghcr.io/devcontainers/features/docker-outside-of-docker:1": {},
        "ghcr.io/devcontainers/features/python:1": {"version": "3.12", "toolsToInstall": "uv"},
    }
    features.update({_FEATURES[s][0]: _FEATURES[s][1] for s in stacks})
    extensions = [e for s in stacks for e in _EXTENSIONS[s]]
    doc = {
        "name": spec.nome,
        "image": "mcr.microsoft.com/devcontainers/base:bookworm",
        "features": features,
        "forwardPorts": sorted({t.porta for t in targets}),
        "customizations": {
            "vscode": {
                "extensions": [*extensions, "ms-azuretools.vscode-docker", "redhat.vscode-yaml"]
            }
        },
    }
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def _dependabot(targets: Targets) -> str:
    lines = [
        "# Atualizações de dependências e imagens base (PRs semanais, agrupados por ecossistema).",
        "version: 2",
        "updates:",
    ]
    folders: dict[str, list[str]] = {"github-actions": ["/"]}
    for t in targets:
        directory = f"/{t.path}" if t.path else "/"
        for ecosystem in (_ECOSYSTEM[t.stack], "docker"):
            folders.setdefault(ecosystem, []).append(directory)
    for ecosystem, directories in folders.items():
        listed = ", ".join(f'"{d}"' for d in dict.fromkeys(directories))
        lines += [
            f"  - package-ecosystem: {ecosystem}",
            f"    directories: [{listed}]",
            "    schedule: {interval: weekly}",
            "    cooldown: {default-days: 7}  # versão nova espera 7 dias (cadeia de suprimentos)",
            "    open-pull-requests-limit: 5",
            '    commit-message: {prefix: "build"}',
            f"    groups: {{{ecosystem}: {{patterns: ['*']}}}}",
        ]
    return "\n".join(lines) + "\n"


def _catalog(spec: NewRepoSpec, ctx: NewRepoContext, targets: Targets, owners: Owners) -> str:
    owner = f"group:default/{owners.squad}"
    values = {
        "REPO": spec.nome,
        "ORG": ctx.org,
        "DESCRICAO": json.dumps(spec.descricao or spec.produto, ensure_ascii=False),
    }
    template = read_template("novo/catalog-info.yaml.tmpl")
    if spec.tipo == "single":
        block = f"  type: service\n  lifecycle: experimental\n  owner: {owner}"
        return fill_template(template, {**values, "KIND": "Component", "SPEC": block})
    system = fill_template(template, {**values, "KIND": "System", "SPEC": f"  owner: {owner}"})
    components = [
        "---\napiVersion: backstage.io/v1alpha1\nkind: Component\nmetadata:\n"
        f"  name: {t.id}\n  annotations:\n    backstage.io/source-location: "
        f"url:https://github.com/{ctx.org}/{spec.nome}/tree/main/{t.path}\nspec:\n"
        f"  type: {'website' if t.stack is Stack.ANGULAR else 'service'}\n"
        f"  lifecycle: experimental\n  owner: {owner}\n  system: {spec.nome}\n"
        for t in targets
    ]
    return system + "".join(components)


def _bc_readmes(spec: NewRepoSpec, targets: Targets, owners: Owners) -> dict[str, str]:
    contexts: dict[str, list[PlannedTarget]] = {}
    for t in targets:
        if t.bc:
            contexts.setdefault(f"apps/{t.categoria}/{t.bc}", []).append(t)
    return {
        f"{folder}/README.md": (
            f"# Bounded context `{members[0].bc}`\n\n"
            "Agrupador de subtargets (não é target: não tem build próprio). Mudança aqui valida "
            "todos os subtargets.\n\n"
            f"- Owner: `{owners.at(owners.squad)}`\n"
            + "".join(f"- `{t.id}`: `{t.path}/` ({_STACK_NAMES[t.stack]})\n" for t in members)
        )
        for folder, members in sorted(contexts.items())
    }


def local_files(
    spec: NewRepoSpec, ctx: NewRepoContext, targets: Targets, owners: Owners
) -> dict[str, str]:
    """Makefile, Compose, Dev Container, Dependabot, README, catálogo, ADR e configs da raiz."""
    banco = any(t.banco for t in targets)
    example = targets[0].id
    values = {
        "REPO": spec.nome,
        "PRODUTO": spec.produto,
        "DESCRICAO": spec.descricao or f"Produto {spec.produto}.",
        "TIPO_TEXTO": tipo_texto(spec),
        "TABELA_ALVOS": targets_table(targets),
        "FERRAMENTAS": ", ".join(_TOOLS[s] for s in stacks_of(targets)),
        "LOCAL_UP_TEXTO": " (e o PostgreSQL)" if banco else "",
        "EXEMPLO_ALVO": example,
        "NIVEL": spec.seguranca.nivel,
        "MODO": spec.seguranca.modo,
        "DOCS": ctx.docs,
        "ENGINE_PIN": f"{ctx.engine_repo}@{ctx.engine_ref}",
        "DB_MIGRATE": _db_migrate(targets),
        "LEAD": owners.at(owners.lead),
        "BANCO_README": (
            "- **Banco:** antes do primeiro deploy, crie em cada namespace o Secret "
            "`<ID>-banco` (chaves `url`, `usuario`, `senha`) com o usuário de migração. "
            "Migrações seguem expandir e contrair (skill `nova-migracao`).\n"
            if banco
            else ""
        ),
        "BANCO_LINHA": (
            "| `infra/database/liquibase/<ID>/` | migrações Liquibase de cada target |\n"
            if banco
            else ""
        ),
    }
    files = {
        "Makefile": fill_template(read_template("novo/Makefile.tmpl"), values),
        "README.md": fill_template(read_template("novo/README.md.tmpl"), values),
        "docs/adr/0001-registro-de-decisoes.md": fill_template(
            read_template("novo/adr-0001.md.tmpl"), values
        ),
        "compose.yaml": _compose(ctx, targets),
        ".env.example": _env_example(targets),
        ".devcontainer/devcontainer.json": _devcontainer(spec, targets),
        ".github/dependabot.yml": _dependabot(targets),
        "catalog-info.yaml": _catalog(spec, ctx, targets, owners),
        ".gitignore": read_template("novo/gitignore.tmpl"),
        ".editorconfig": read_template("novo/editorconfig.tmpl"),
        ".dockerignore": read_template("novo/dockerignore.tmpl"),
    }
    files.update(_bc_readmes(spec, targets, owners))
    return files
