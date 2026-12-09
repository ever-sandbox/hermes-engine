"""``hermes novo``: a árvore gerada, o pedido e a edição do hermes-org.yml."""

import itertools
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from hermes.adapters.yaml_loader import load_all_yaml, parse_contract
from hermes.contracts.new_repo import NewRepoSpec
from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.new_repo import add_repository
from hermes.domain.overlay_images import ImageRef
from hermes.domain.promotion import with_images
from hermes.domain.targets import discover_targets
from hermes.services.new_repo import build_tree
from hermes.services.new_repo_context import NewRepoContext
from hermes.services.new_repo_text import plan_markdown

ROOT = Path(__file__).resolve().parents[2]
CTX = NewRepoContext("acme", "acme/hermes-engine", "0.43.0", "ghcr.io/acme")


def spec(**changes: Any) -> NewRepoSpec:
    doc: dict[str, Any] = {
        "version": 1,
        "tipo": "monorepo",
        "nome": "varejo-lojas-loja",
        "produto": "loja",
        "alvos": [
            {"categoria": "backend", "nome": "loja-api", "stack": "dotnet", "banco": True},
            {
                "categoria": "backend",
                "nome": "api",
                "bc": "catalogo",
                "stack": "java",
                "banco": True,
                "porta": 8081,
            },
            {"categoria": "frontend", "nome": "web-portal", "stack": "angular"},
        ],
        "pedido_por": "alguem",
    }
    doc.update(changes)
    return NewRepoSpec.model_validate(doc)


def single(stack: str = "dotnet", banco: bool = True) -> NewRepoSpec:
    alvo = {"stack": stack, "banco": banco, "porta": 8080}
    return spec(tipo="single", nome="acme-pedidos", produto="pedidos", alvos=[alvo])


def test_single_dotnet_with_database_lives_at_the_root() -> None:
    tree = build_tree(single(), CTX)
    assert [t.id for t in discover_targets(tree)] == ["root"]
    for path in (
        "Dockerfile",
        "pedidos.sln",
        "src/Pedidos.Api/Program.cs",
        "tests/Pedidos.UnitTests/SaudacaoTests.cs",
        "infra/kubernetes/kustomize/root/base/deployment.yaml",
        "infra/kubernetes/kustomize/root/overlays/dev/banco.yaml",
        "infra/database/liquibase/root/changelog-master.xml",
        "infra/kubernetes/components/liquibase/job-presync.yaml",
        ".github/workflows/hermes.yml",
        ".hermes/waivers.yml",
    ):
        assert path in tree, path
    assert not any(p.startswith("apps/") for p in tree)
    config = parse_contract(tree["hermes.yml"], "hermes.yml", HermesRepoConfig)
    assert config.engine.ref == "hermes/v0.43.0"
    assert config.banco is not None
    assert config.banco.imagem_base == "ghcr.io/acme/hermes-liquibase:0.43.0"
    assert config.alvos.smoke["root"].porta == 8080


def test_database_component_only_before_production_digest() -> None:
    tree = build_tree(single(), CTX)
    overlays = "infra/kubernetes/kustomize/root/overlays"
    for env in ("dev", "homolog"):
        doc = load_all_yaml(tree[f"{overlays}/{env}/kustomization.yaml"], env)[0]
        assert doc["components"] == ["../../../../components/liquibase"]
        assert "banco.yaml" in doc["resources"]
        assert "images" not in doc  # o digest é da promoção
    # Produção sem overlay: renderizaria a imagem sem digest (CFG011); a 1ª promoção o cria.
    assert not any(path.startswith(f"{overlays}/prod/") for path in tree)
    assert with_images(None, ImageRef("ghcr.io/acme/root", "sha256:" + "a" * 64), "root")[
        "resources"
    ] == ["../../base"]
    banco = load_all_yaml(tree[f"{overlays}/homolog/banco.yaml"], "banco")[0]
    assert banco["data"] == {
        "target": "root",
        "imagem": "ghcr.io/acme/acme-pedidos/root-banco",
        "contextos": "homolog",
        "modo": "aplicar",
    }


def test_changelog_is_valid_and_empty() -> None:
    xml = build_tree(single(), CTX)["infra/database/liquibase/root/changelog-master.xml"]
    root = ET.fromstring(xml)  # noqa: S314 - texto gerado pelo próprio teste
    assert root.tag.endswith("databaseChangeLog")
    assert list(root) == []
    assert "expandir e contrair" in xml


def test_liquibase_component_matches_the_engine_component() -> None:
    tree = build_tree(single(), CTX)
    for path in (ROOT / "components" / "liquibase").iterdir():
        assert tree[f"infra/kubernetes/components/liquibase/{path.name}"] == path.read_text()


def test_monorepo_targets_follow_the_standard() -> None:
    tree = build_tree(spec(), CTX)
    found = {t.id: (t.path, t.stack.value) for t in discover_targets(tree)}
    assert found == {
        "loja-api": ("apps/backend/loja-api", "dotnet"),
        "catalogo-api": ("apps/backend/catalogo/api", "java"),
        "web-portal": ("apps/frontend/web-portal", "angular"),
    }
    assert "apps/backend/catalogo/README.md" in tree
    assert "apps/backend/catalogo/api/src/main/java/loja/catalogoapi/App.java" in tree
    assert "apps/backend/loja-api/src/Loja.LojaApi.Api/Loja.LojaApi.Api.csproj" in tree
    lock = json.loads(tree["apps/frontend/web-portal/package-lock.json"])
    assert lock["name"] == lock["packages"][""]["name"] == "web-portal"
    assert "infra/database/liquibase/web-portal/changelog-master.xml" not in tree
    assert (
        "COPY apps/backend/catalogo/api/pom.xml ." in tree["apps/backend/catalogo/api/Dockerfile"]
    )


def test_codeowners_follow_monorepo_pattern() -> None:
    lines = [
        line.split()
        for line in build_tree(spec(), CTX)[".github/CODEOWNERS"].splitlines()
        if line and not line.startswith("#")
    ]
    rules = {path: owners for path, *owners in lines}
    assert lines[0] == ["*", "@acme/devops"]
    assert rules["/apps/"] == ["@acme/squad-loja"]
    assert "@acme/banco-de-dados" in rules["/infra/database/"]
    assert "@acme/sre" in rules["/infra/kubernetes/"]
    assert rules["/infra/releases/"] == ["@acme/squad-loja-release-manager"]
    assert "@acme/squad-loja-lead" in rules["/hermes.yml"]
    assert "@acme/squad-loja-lead" in rules["/.github/"]


def test_teams_from_the_request_win_over_the_defaults() -> None:
    times = {"squad": "time-a", "lead": "time-a-lead", "release_manager": "time-a-rm"}
    codeowners = build_tree(spec(times=times), CTX)[".github/CODEOWNERS"]
    assert "@acme/time-a-rm" in codeowners
    assert "squad-loja" not in codeowners


@pytest.mark.parametrize(
    ("tipo", "stack", "banco"),
    [
        combo
        for combo in itertools.product(
            ("single", "monorepo"), ("dotnet", "java", "angular"), (True, False)
        )
        if combo[1:] != ("angular", True)  # angular não tem banco
    ],
)
def test_every_generated_hermes_yml_is_valid(tipo: str, stack: str, banco: bool) -> None:
    alvo = {"categoria": "backend", "nome": "app-x", "stack": stack, "banco": banco}
    tree = build_tree(spec(tipo=tipo, alvos=[alvo]), CTX)
    config = parse_contract(tree["hermes.yml"], "hermes.yml", HermesRepoConfig)
    assert (config.banco is not None) is banco
    for path, text in tree.items():
        if path.endswith((".yaml", ".yml")):
            load_all_yaml(text, path)
        if path.endswith(".json"):
            json.loads(text)


def test_images_carry_the_repository_name() -> None:
    """ADR 0039: <registry>/<repositório>/<target>; o mesmo ID em outro repositório não colide."""
    tree = build_tree(spec(), CTX)
    base = "infra/kubernetes/kustomize/loja-api/base/deployment.yaml"
    assert "image: ghcr.io/acme/varejo-lojas-loja/loja-api\n" in tree[base]
    banco = tree["infra/kubernetes/kustomize/loja-api/overlays/dev/banco.yaml"]
    assert "imagem: ghcr.io/acme/varejo-lojas-loja/loja-api-banco " in banco
    assert "`ghcr.io/acme/varejo-lojas-loja/<ID>`" in tree["AGENTS.md"]
    other = build_tree(spec(nome="outro-repo"), CTX)
    assert "image: ghcr.io/acme/outro-repo/loja-api\n" in other[base]


def test_merge_queue_choice_goes_to_hermes_yml() -> None:
    """ADR 0040: o pedido escolhe a fila; ausente, o hermes.yml não diz nada (vale a da org)."""
    assert "fila_de_merge" not in build_tree(spec(), CTX)["hermes.yml"]
    for wanted in (True, False):
        text = build_tree(spec(fila_de_merge=wanted), CTX)["hermes.yml"]
        config = parse_contract(text, "hermes.yml", HermesRepoConfig)
        assert config.fila_de_merge is wanted
    plan = plan_markdown(spec(fila_de_merge=False), "acme", build_tree(spec(), CTX))
    assert "fila de merge desligada por enquanto" in plan


def test_skills_and_ai_files() -> None:
    tree = build_tree(spec(), CTX)
    assert tree["CLAUDE.md"].startswith("@AGENTS.md\n")
    for name in ("novo-target", "nova-migracao", "novo-bounded-context", "revisar-antes-do-pr"):
        text = tree[f".claude/skills/{name}/SKILL.md"]
        head = text.split("---\n")[1]
        meta = load_all_yaml(head, name)[0]
        assert meta["name"] == name
        assert len(meta["description"]) > 40
    agents, copilot = tree["AGENTS.md"], tree[".github/copilot-instructions.md"]
    regras = copilot.split("## Regras", 1)[1]
    assert regras.strip() in agents  # mesmo texto nos dois
    assert "CMT001" in agents
    assert "TBD001" in agents
    assert "DB001" in agents
    assert "`catalogo-api`" in agents
    dotnet = tree[".github/instructions/dotnet.instructions.md"]
    assert dotnet.startswith('---\napplyTo: "apps/backend/loja-api/**"\n---\n')
    assert ".github/instructions/banco.instructions.md" in tree


def test_single_repo_skips_monorepo_skills() -> None:
    tree = build_tree(single(banco=False), CTX)
    assert ".claude/skills/novo-target/SKILL.md" not in tree
    assert ".claude/skills/nova-migracao/SKILL.md" in tree
    assert ".github/instructions/banco.instructions.md" not in tree
    assert 'applyTo: "**"' in tree[".github/instructions/dotnet.instructions.md"]


def test_local_files() -> None:
    tree = build_tree(spec(), CTX)
    compose = load_all_yaml(tree["compose.yaml"], "compose")[0]
    ports = [p for s in compose["services"].values() for p in s.get("ports", [])]
    hosts = [p.split(":")[0] for p in ports]
    assert len(hosts) == len(set(hosts))  # duas apps na 8080 não colidem no host
    dependabot = load_all_yaml(tree[".github/dependabot.yml"], "dependabot")[0]
    ecosystems = {u["package-ecosystem"] for u in dependabot["updates"]}
    assert ecosystems == {"github-actions", "nuget", "maven", "npm", "docker"}
    assert "acme/hermes-engine@hermes/v0.43.0" in tree["Makefile"]
    devcontainer = json.loads(tree[".devcontainer/devcontainer.json"])
    assert "ghcr.io/devcontainers/features/java:1" in devcontainer["features"]
    docs = load_all_yaml(tree["catalog-info.yaml"], "catalog")
    assert [d["kind"] for d in docs] == ["System", "Component", "Component", "Component"]


def test_tree_is_deterministic() -> None:
    assert build_tree(spec(), CTX) == build_tree(spec(), CTX)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {
                "alvos": [
                    {"categoria": "backend", "nome": "api", "bc": "loja", "stack": "java"},
                    {"categoria": "frontend", "nome": "loja-api", "stack": "dotnet"},
                ]
            },
            "IDs de target repetidos: loja-api",
        ),
        (
            {
                "alvos": [
                    {"categoria": "frontend", "nome": "web", "stack": "angular", "banco": True}
                ]
            },
            "angular não tem banco",
        ),
        (
            {
                "alvos": [
                    {"categoria": "backend", "nome": "loja", "stack": "java"},
                    {"categoria": "backend", "nome": "api", "bc": "loja", "stack": "java"},
                ]
            },
            "é target e bounded context",
        ),
        ({"nome": "Loja-Grande"}, "nome"),
        ({"nome": "loja-"}, "nome"),
        ({"nome": "lj"}, "nome"),
        ({"produto": "1loja"}, "produto"),
        ({"alvos": []}, "alvos"),
        ({"seguranca": {"nivel": "wood"}}, "nivel"),
        ({"visibilidade": "public"}, "visibilidade"),
        ({"pedido_por": "-x"}, "pedido_por"),
        ({"extra": 1}, "extra"),
    ],
)
def test_invalid_requests_are_refused(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        spec(**changes)


def test_single_takes_exactly_one_target() -> None:
    two = [{"stack": "dotnet"}, {"stack": "java"}]
    with pytest.raises(ValidationError, match="exatamente 1 target"):
        spec(tipo="single", alvos=two)


def test_single_ignores_names_of_its_target() -> None:
    alvo = {"categoria": "frontend", "nome": "qualquer", "bc": "ctx", "stack": "java"}
    targets = spec(tipo="single", alvos=[alvo]).planned_targets()
    assert [(t.id, t.path) for t in targets] == [("root", "")]


ORG = """version: 1
engine:
  repo: acme/hermes-engine
  ref: hermes/v0.1.0
registry: ghcr.io/acme
aprovadores_padrao: [acme*plataforma]
governanca:
  repositorios: [hermes-engine, loja]   # comentário preservado
  aprovacoes_minimas: 1
"""


def test_add_repository_to_flow_list() -> None:
    updated = add_repository(ORG, "novo-repo")
    assert "  repositorios: [hermes-engine, loja, novo-repo]   # comentário preservado\n" in updated
    assert updated.replace(", novo-repo", "") == ORG
    config = parse_contract(updated, "hermes-org.yml", HermesOrgConfig)
    assert config.governanca.repositorios[-1] == "novo-repo"
    assert add_repository(updated, "novo-repo") == updated


def test_add_repository_to_block_list() -> None:
    text = ORG.replace(
        "  repositorios: [hermes-engine, loja]   # comentário preservado\n",
        "  repositorios:\n    - hermes-engine\n    - loja  # time loja\n",
    )
    updated = add_repository(text, "novo-repo")
    assert "    - loja  # time loja\n    - novo-repo\n  aprovacoes_minimas" in updated


def test_add_repository_without_list_is_explicit() -> None:
    with pytest.raises(ValueError, match="governanca"):
        add_repository("version: 1\n", "x")
    with pytest.raises(ValueError, match="repositorios"):
        add_repository("governanca:\n  code_owners: true\n", "x")
