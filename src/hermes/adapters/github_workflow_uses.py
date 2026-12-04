"""Coleta do que os workflows e as actions compostas de um repositório usam (só leitura)."""

import re
from functools import partial
from typing import Any
from urllib.parse import quote

from hermes.adapters.github import GitHubClient
from hermes.adapters.github_branch_rules import tag_protection
from hermes.adapters.github_fetch import Json, fetch
from hermes.adapters.yaml_loader import ContractError, load_yaml

__all__ = ["action_uses", "own_references", "repo_actions", "repo_workflows", "workflow_uses"]

_WORKFLOWS_DIR = ".github/workflows"
_ACTION_FILE = re.compile(r"(?:^|/)action\.ya?ml$")
_SHA = re.compile(r"[0-9a-f]{40}")


def _step_uses(steps: Any) -> list[Any]:
    return [s.get("uses") for s in steps if isinstance(s, dict)] if isinstance(steps, list) else []


def _texts(values: list[Any]) -> list[str]:
    return list(dict.fromkeys(v for v in values if isinstance(v, str)))


def _load(text: str, source: str) -> Any:
    """YAML lido; ``None`` se vazio (a API omite arquivo grande) ou ilegível."""
    if not text.strip():
        return None
    try:
        return load_yaml(text, source)
    except ContractError:
        return None


def workflow_uses(text: str, source: str) -> list[str] | None:
    """Valores de ``uses`` (jobs reutilizáveis e passos), na ordem, sem repetir; ``None`` se
    o YAML não puder ser lido."""
    data = _load(text, source)
    if data is None:
        return None
    jobs = data.get("jobs") if isinstance(data, dict) else None
    uses: list[Any] = []
    for job in jobs.values() if isinstance(jobs, dict) else ():
        if isinstance(job, dict):
            uses += [job.get("uses"), *_step_uses(job.get("steps"))]
    return _texts(uses)


def action_uses(text: str, source: str) -> list[str] | None:
    """``uses`` de uma action composta e a imagem ``docker://`` de uma action de contêiner."""
    data = _load(text, source)
    if data is None:
        return None
    runs = data.get("runs") if isinstance(data, dict) else None
    if not isinstance(runs, dict):
        return []
    image = runs.get("image")
    pulled = [image] if isinstance(image, str) and image.startswith("docker://") else []
    return _texts([*_step_uses(runs.get("steps")), *pulled])


def _read(gh: GitHubClient, slug: str, path: str) -> str:
    try:
        found = fetch(partial(gh.read_file, slug, quote(path)))
    except UnicodeDecodeError:
        return ""
    return "" if found is None else str(found[0])


def repo_workflows(gh: GitHubClient, slug: str, absent: list[Json] | None) -> list[Json] | None:
    """Workflows e o que usam. ``absent``: resposta para 404 (``None`` se pode ser sem acesso)."""
    listing = fetch(lambda: gh.get(f"/repos/{slug}/contents/{_WORKFLOWS_DIR}"), absent=absent)
    if not isinstance(listing, list):
        return None
    return [
        {"caminho": path, "usos": workflow_uses(_read(gh, slug, path), f"{slug}:{path}")}
        for path in sorted(str(e.get("path")) for e in listing if e.get("type") == "file")
        if path.endswith((".yml", ".yaml"))
    ]


def repo_actions(gh: GitHubClient, slug: str, branch: str) -> list[Json] | None:
    """``action.yml`` de qualquer pasta da branch padrão; ``None`` se a árvore veio cortada."""
    path = f"/repos/{slug}/git/trees/{quote(branch, safe='')}?recursive=1"
    tree = fetch(lambda: gh.get(path))
    if not isinstance(tree, dict) or tree.get("truncated") or "tree" not in tree:
        return None
    found = sorted(
        str(e.get("path"))
        for e in tree["tree"]
        if e.get("type") == "blob" and _ACTION_FILE.search(str(e.get("path")))
    )
    return [{"caminho": p, "usos": action_uses(_read(gh, slug, p), f"{slug}:{p}")} for p in found]


def _ref_exists(gh: GitHubClient, slug: str, kind: str, ref: str) -> bool | None:
    found = fetch(lambda: gh.get(f"/repos/{slug}/git/ref/{kind}/{quote(ref)}"), absent=False)
    if found is None:
        return None
    return isinstance(found, dict) and found.get("ref") == f"refs/{kind}/{ref}"


def _ref_kind(gh: GitHubClient, slug: str, ref: str) -> str | None:
    """``branch`` ganha na dúvida (nome repetido): branch se move."""
    branch, tag = _ref_exists(gh, slug, "heads", ref), _ref_exists(gh, slug, "tags", ref)
    if branch is None or tag is None:
        return None
    if branch:
        return "branch"
    return "tag" if tag else None


def _reference(gh: GitHubClient, slug: str, ref: str) -> Json:
    kind = _ref_kind(gh, slug, ref)
    protection = tag_protection(gh, slug, ref) if kind == "tag" else {"protecoes": None}
    return {"alvo": slug, "ref": ref, "tipo": kind, **protection}


def _parse(org: str, use: str) -> tuple[str, str] | None:
    """(``org/repo``, ref) de um workflow reutilizável da própria org sem SHA."""
    path, _, ref = use.partition("@")
    parts = path.split("/")
    if len(parts) < 5 or parts[0].lower() != org.lower() or parts[2:4] != [".github", "workflows"]:
        return None
    if not ref or _SHA.fullmatch(ref):
        return None
    return "/".join(parts[:2]).lower(), ref


def own_references(gh: GitHubClient, org: str, repos: list[Json]) -> list[Json]:
    """Tags e branches da própria org usadas em workflows reutilizáveis, e a proteção delas."""
    wanted = {
        found
        for repo in repos
        for file in [*(repo["workflows"] or []), *(repo["actions"] or [])]
        for use in file["usos"] or []
        if (found := _parse(org, use))
    }
    return [_reference(gh, slug, ref) for slug, ref in sorted(wanted)]
