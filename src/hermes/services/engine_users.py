"""Quem na org usa o Hermes, em que versão, e os arquivos que fixam essa versão."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from hermes.adapters.github import GitHubClient
from hermes.adapters.github_engine_users import OrgRepo, file_at, org_repos, workflow_texts
from hermes.adapters.yaml_loader import ContractError, load_yaml
from hermes.domain.engine_pin import caller_refs, calls_engine, config_ref_replaced, retarget_caller
from hermes.domain.rings import oldest

__all__ = ["CONFIG_FILE", "EngineUser", "engine_users", "pinned_files"]

CONFIG_FILE = "hermes.yml"


@dataclass(frozen=True)
class EngineUser:
    """Repositório que usa o Hermes: o ``hermes.yml`` e os callers do engine."""

    repo: OrgRepo
    config: str | None
    callers: Mapping[str, str] = field(default_factory=dict)

    def refs(self, engine: str) -> list[str]:
        """Versões citadas: ``engine.ref`` e as dos callers."""
        found = [_config_ref(self.config)] if self.config is not None else []
        found += [r for text in self.callers.values() for r in caller_refs(text, engine)]
        return [r for r in found if r]

    def current(self, engine: str) -> str | None:
        """A versão mais antiga ainda em uso em algum dos arquivos."""
        return oldest(self.refs(engine))


def _config_ref(text: str | None) -> str | None:
    try:
        data: Any = load_yaml(text or "", CONFIG_FILE)
    except ContractError:
        return None
    engine = data.get("engine") if isinstance(data, dict) else None
    ref = engine.get("ref") if isinstance(engine, dict) else None
    return ref if isinstance(ref, str) else None


def engine_users(gh: GitHubClient, org: str, engine: str) -> list[EngineUser]:
    """Repositórios da org com ``engine.ref`` no ``hermes.yml`` ou caller do engine (o próprio
    engine fica de fora)."""
    users: list[EngineUser] = []
    for repo in org_repos(gh, org):
        if repo.slug.lower() == engine.lower():
            continue
        config = file_at(gh, repo.slug, CONFIG_FILE, repo.default_branch)
        texts = workflow_texts(gh, repo.slug, repo.default_branch)
        callers = {p: t for p, t in texts.items() if calls_engine(t, engine)}
        user = EngineUser(repo, config, callers)
        if user.refs(engine):
            users.append(user)
    return users


def pinned_files(user: EngineUser, engine: str, ref: str) -> dict[str, str]:
    """Arquivos com a versão trocada para ``ref`` (só os que mudam).

    ``hermes.yml`` cujo ``engine.ref`` não dá para trocar sem reescrever o arquivo é erro de
    config: o time ajusta à mão."""
    files: dict[str, str] = {}
    if user.config is not None and _config_ref(user.config):
        replaced = config_ref_replaced(user.config, ref)
        if replaced is None:
            msg = f"{user.repo.slug}:{CONFIG_FILE}: engine.ref num formato que o bump não troca"
            raise ContractError(msg)
        files[CONFIG_FILE] = replaced
    for path, text in user.callers.items():
        files[path] = retarget_caller(text, engine, ref)
    before = {CONFIG_FILE: user.config or "", **user.callers}
    return {path: text for path, text in files.items() if text != before[path]}
