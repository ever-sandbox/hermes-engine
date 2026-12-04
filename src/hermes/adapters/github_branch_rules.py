"""Proteção efetiva da branch padrão e das tags: rulesets e proteção clássica (só leitura).

Só traduz fatos: de onde vem cada regra, quem pode passar por cima (``bypass``) e qual App pode
publicar cada check. Quem julga é o OPA.
"""

import re
from collections.abc import Iterable
from functools import partial
from typing import Any
from urllib.parse import quote

from hermes.adapters.github import GitHubClient
from hermes.adapters.github_fetch import Json, fetch, fetch_list

__all__ = ["branch_rules", "ref_matches", "tag_protection"]

_BOOLS = (
    "pr_obrigatorio",
    "code_owners",
    "descarta_aprovacoes",
    "conversas_resolvidas",
    "bloqueia_force_push",
    "bloqueia_exclusao",
)


def _actors(raw: Any) -> list[Json] | None:
    """Quem pode passar por cima; a API só mostra a quem pode escrever (ausente = ``None``)."""
    if not isinstance(raw, list):
        return None
    return [
        {"tipo": str(a.get("actor_type")), "id": a.get("actor_id"), "modo": a.get("bypass_mode")}
        for a in raw
    ]


def _ruleset(gh: GitHubClient, slug: str, ruleset_id: Any) -> Json:
    found = fetch(lambda: gh.get(f"/repos/{slug}/rulesets/{ruleset_id}"))
    return found if isinstance(found, dict) else {}


def _from_rules(rules: list[Json]) -> Json:
    """Regras de um ruleset (``GET /rules/branches/{b}``) no formato do contrato."""
    params = [r.get("parameters") or {} for r in rules if r.get("type") == "pull_request"]
    kinds = {r.get("type") for r in rules}
    checks = [
        {"contexto": str(c.get("context")), "app_id": c.get("integration_id")}
        for r in rules
        if r.get("type") == "required_status_checks"
        for c in (r.get("parameters") or {}).get("required_status_checks", [])
    ]
    return {
        "pr_obrigatorio": bool(params),
        "aprovacoes": max(
            (int(p.get("required_approving_review_count", 0)) for p in params), default=0
        ),
        "code_owners": any(p.get("require_code_owner_review") for p in params),
        "descarta_aprovacoes": any(p.get("dismiss_stale_reviews_on_push") for p in params),
        "conversas_resolvidas": any(p.get("required_review_thread_resolution") for p in params),
        "bloqueia_force_push": "non_fast_forward" in kinds,
        "bloqueia_exclusao": "deletion" in kinds,
        "checks": checks,
    }


def _rulesets(gh: GitHubClient, slug: str, branch: str) -> list[Json] | None:
    rules = fetch_list(gh, f"/repos/{slug}/rules/branches/{quote(branch)}")
    if rules is None:
        return None
    by_id: dict[Any, list[Json]] = {}
    for rule in rules:
        by_id.setdefault(rule.get("ruleset_id"), []).append(rule)
    sources = []
    for ruleset_id, own in by_id.items():
        detail = {} if ruleset_id is None else _ruleset(gh, slug, ruleset_id)
        sources.append(
            {
                "origem": "ruleset",
                "nome": str(detail.get("name") or ruleset_id or "?"),
                "bypass": _actors(detail.get("bypass_actors")),
                **_from_rules(own),
            }
        )
    return sources


def _enabled(raw: Json, key: str) -> bool:
    return bool((raw.get(key) or {}).get("enabled"))


def _classic_bypass(raw: Json, reviews: Json) -> list[Json]:
    """Administradores (sem ``enforce_admins``) e quem foi liberado do pull request."""
    actors: list[Json] = []
    if not _enabled(raw, "enforce_admins"):
        actors.append({"tipo": "RepositoryAdmin", "id": None, "modo": "always"})
    allowed = reviews.get("bypass_pull_request_allowances") or {}
    for key, kind in (("users", "User"), ("teams", "Team"), ("apps", "Integration")):
        actors.extend(
            {"tipo": kind, "id": a.get("id"), "modo": "pull_request"}
            for a in allowed.get(key) or []
        )
    return actors


def _from_classic(raw: Json) -> Json:
    reviews = raw.get("required_pull_request_reviews") or {}
    status = raw.get("required_status_checks") or {}
    return {
        "origem": "protecao_classica",
        "nome": "proteção clássica",
        "bypass": _classic_bypass(raw, reviews),
        "pr_obrigatorio": "required_pull_request_reviews" in raw,
        "aprovacoes": int(reviews.get("required_approving_review_count") or 0),
        "code_owners": bool(reviews.get("require_code_owner_reviews")),
        "descarta_aprovacoes": bool(reviews.get("dismiss_stale_reviews")),
        "conversas_resolvidas": _enabled(raw, "required_conversation_resolution"),
        "bloqueia_force_push": not _enabled(raw, "allow_force_pushes"),
        "bloqueia_exclusao": not _enabled(raw, "allow_deletions"),
        "checks": [
            {"contexto": str(c.get("context")), "app_id": c.get("app_id")}
            for c in status.get("checks") or []
        ],
    }


def _classic(gh: GitHubClient, slug: str, branch: str, empty: bool) -> list[Json] | None:
    """Proteção clássica: ``[]`` = não há; ``None`` = existe (ou pode existir) e não foi lida."""
    path = f"/repos/{slug}/branches/{quote(branch, safe='')}"
    found = fetch(lambda: gh.get(path))
    if not isinstance(found, dict):
        return [] if empty else None
    if not _enabled(found, "protection"):
        return [] if isinstance(found.get("protection"), dict) else None
    detail = fetch(lambda: gh.get(f"{path}/protection"))
    return [_from_classic(detail)] if isinstance(detail, dict) else None


def branch_rules(gh: GitHubClient, slug: str, branch: str, empty: bool) -> Json | None:
    """Soma de rulesets e proteção clássica.

    Fonte que não foi lida pode trazer mais regras: o que as outras não provam vira ``None``.
    """
    rulesets = _rulesets(gh, slug, branch)
    classic = _classic(gh, slug, branch, empty)
    if rulesets is None and classic is None:
        return None
    unread = [
        name
        for name, found in (("rulesets", rulesets), ("protecao_classica", classic))
        if found is None
    ]
    sources = [*(rulesets or []), *(classic or [])]

    def total(key: str) -> bool | None:
        if any(s[key] for s in sources):
            return True
        return None if unread else False

    contexts = sorted({c["contexto"] for s in sources for c in s["checks"]})
    return {
        **{key: total(key) for key in _BOOLS},
        "aprovacoes": None if unread else max((s["aprovacoes"] for s in sources), default=0),
        "checks_obrigatorios": None if unread else contexts,
        "fontes": sources,
        "fontes_nao_lidas": unread,
    }


def _glob(pattern: str) -> re.Pattern[str]:
    """``fnmatch`` do GitHub: ``*`` e ``?`` não passam de ``/``; ``**`` passa."""
    parts = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    tokens = re.split(r"(\*\*/|\*\*|\*|\?)", pattern)
    return re.compile("".join(parts.get(t, re.escape(t)) for t in tokens))


def _any_match(patterns: Iterable[Any], ref: str, odd: bool) -> bool:
    """``odd``: resposta para padrão com classes (``[...]``), que não é interpretado aqui."""
    for pattern in map(str, patterns):
        if pattern == "~ALL":
            return True
        if any(c in pattern for c in "[]{}\\"):
            if odd:
                return True
            continue
        if _glob(pattern).fullmatch(ref):
            return True
    return False


def ref_matches(conditions: Any, ref: str) -> bool:
    """O ruleset vale para ``ref``? Na dúvida, não (nunca diz protegido sem certeza)."""
    names = (conditions or {}).get("ref_name") or {}
    included = _any_match(names.get("include") or [], ref, odd=False)
    return included and not _any_match(names.get("exclude") or [], ref, odd=True)


def tag_protection(gh: GitHubClient, slug: str, tag: str) -> Json:
    """Regras de ruleset que valem para a tag e quem passa por cima de cada ruleset."""
    listed = fetch(partial(gh.get, f"/repos/{slug}/rulesets?targets=tag&per_page=100"))
    if not isinstance(listed, list):
        return {"protecoes": None}
    found: list[Json] = []
    for item in listed:
        if item.get("target") != "tag" or item.get("enforcement") != "active":
            continue
        detail = _ruleset(gh, slug, item.get("id"))
        if not detail:
            return {"protecoes": None}
        if ref_matches(detail.get("conditions"), f"refs/tags/{tag}"):
            found.append(
                {
                    "nome": str(detail.get("name")),
                    "regras": sorted({str(r.get("type")) for r in detail.get("rules") or []}),
                    "bypass": _actors(detail.get("bypass_actors")),
                }
            )
    return {"protecoes": found}
