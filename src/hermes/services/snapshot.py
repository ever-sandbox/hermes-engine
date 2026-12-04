"""Fotografia de uma revisão: config, waivers, alvos e grafo de dependências."""

from dataclasses import dataclass

from hermes.adapters.git import GitRepo
from hermes.adapters.yaml_loader import parse_contract
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.contracts.waivers import WaiversFile
from hermes.domain.governance import WAIVERS_FILE, SecuritySetting, WaiverEntry
from hermes.domain.targets import Stack, Target, discover_targets, dotnet_references, owner_of

__all__ = [
    "CONFIG_FILE",
    "Snapshot",
    "security_of",
    "take_snapshot",
    "targets_at",
    "union_graph",
]

CONFIG_FILE = "hermes.yml"


@dataclass(frozen=True)
class Snapshot:
    """Estado de uma revisão do repositório, já validado pelos contratos."""

    sha: str
    config: HermesRepoConfig | None
    waivers: tuple[WaiverEntry, ...]
    targets: tuple[Target, ...]
    graph: dict[str, frozenset[str]]


def _waivers(repo: GitRepo, sha: str) -> tuple[WaiverEntry, ...]:
    text = repo.read_file(sha, WAIVERS_FILE)
    if text is None:
        return ()
    parsed = parse_contract(text, f"{WAIVERS_FILE}@{sha[:7]}", WaiversFile)
    return tuple(WaiverEntry(w.regra, w.alvo, w.dono, w.criado, w.expira) for w in parsed.waivers)


def _graph(
    repo: GitRepo, sha: str, targets: tuple[Target, ...], files: tuple[str, ...]
) -> dict[str, frozenset[str]]:
    """Dependências .NET: todos os ``.csproj`` de cada target (inclusive src/ e tests/)."""
    graph: dict[str, frozenset[str]] = {t.id: frozenset() for t in targets}
    for csproj in (f for f in files if f.endswith(".csproj")):
        owner = owner_of(csproj, targets)
        if owner is None or owner.stack is not Stack.DOTNET:
            continue
        deps = set(graph[owner.id])
        for ref in dotnet_references(csproj, repo.read_file(sha, csproj) or ""):
            dep = owner_of(ref, targets)
            if dep is not None and dep.id != owner.id:
                deps.add(dep.id)
        graph[owner.id] = frozenset(deps)
    return graph


def take_snapshot(repo: GitRepo, rev: str) -> Snapshot:
    """Lê config, waivers, alvos e grafo de uma revisão. Contrato inválido levanta erro."""
    sha = repo.resolve(rev)
    text = repo.read_file(sha, CONFIG_FILE)
    config = (
        None if text is None else parse_contract(text, f"{CONFIG_FILE}@{sha[:7]}", HermesRepoConfig)
    )
    files = repo.list_files(sha)
    targets = discover_targets(files)
    return Snapshot(sha, config, _waivers(repo, sha), targets, _graph(repo, sha, targets, files))


def targets_at(
    repo: GitRepo, rev: str
) -> tuple[tuple[Target, ...], dict[str, frozenset[str]], tuple[str, ...]]:
    """Alvos, grafo e arquivos de uma revisão, sem ler a config (commit antigo pode ter uma que o
    contrato de hoje não aceita)."""
    files = repo.list_files(rev)
    targets = discover_targets(files)
    return targets, _graph(repo, rev, targets, files), files


def union_graph(*snapshots: Snapshot) -> dict[str, frozenset[str]]:
    """União dos grafos: uma aresta removida no PR ainda conta (impacto conservador)."""
    merged: dict[str, frozenset[str]] = {}
    for snap in snapshots:
        for target_id, deps in snap.graph.items():
            merged[target_id] = merged.get(target_id, frozenset()) | deps
    return merged


def security_of(config: HermesRepoConfig) -> SecuritySetting:
    """Converte o bloco ``seguranca`` do contrato para o domínio."""
    return SecuritySetting(config.seguranca.nivel, config.seguranca.modo)
