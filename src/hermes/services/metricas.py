"""``hermes metricas``: DORA e trunk-based de um repositório, do git (e do GitHub, se houver).

Do git sai o essencial, igual em qualquer máquina: o que entrou na main (PRs de código), quando
cada mudança chegou a produção (a origem da imagem no overlay, como na trilha da Fase C), as
entregas, os rollbacks e os hotfixes de produção, e o tamanho de cada PR. Com o GitHub vêm a
idade de cada branch (commits do PR), a % de tempo com a main verde e quantos PRs entraram com
a main vermelha. É o mesmo documento que o portal mostra em ``/metricas`` (artefato
``hermes-metricas`` da entrega).
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from hermes.adapters.git import GitRepo, GitTree
from hermes.domain.branding import Brand, document, table
from hermes.domain.dora import (
    Change,
    Deploy,
    DeployKind,
    Stats,
    failure_rate,
    green_share,
    restore_times,
    stats,
    would_block,
)
from hermes.domain.promotion import EnvSpec
from hermes.domain.rollback import is_rollback_commit
from hermes.domain.trail import code_pr_number
from hermes.domain.trunk import TrunkPolicy, counted_lines
from hermes.services.overlays import digests_in
from hermes.services.trail import TrailReader

__all__ = [
    "METRICS_FILE",
    "WINDOW_DAYS",
    "GitHubFacts",
    "MetricsRequest",
    "metrics_doc",
    "metrics_text",
]

METRICS_FILE = "hermes-metricas.json"
WINDOW_DAYS = 30
MAX_COMMITS = 400
"""Teto de commits lidos (repositório muito ativo: a janela fica menor, e o documento diz)."""
_DAY = 86_400
_HOTFIX = ("hermes: hotfix", "chore(hermes): hotfix")


@dataclass(frozen=True)
class GitHubFacts:
    """Leituras do GitHub (opcionais): ``None`` = sem token, a métrica fica de fora."""

    state: Callable[[str], str | None] | None = None
    """Commit -> estado do ``Hermes CI``."""
    started: Callable[[int], int | None] | None = None
    """PR -> data de autoria do commit mais antigo."""


@dataclass(frozen=True)
class MetricsRequest:
    """O que medir."""

    repo: GitRepo
    rev: str
    envs: Sequence[EnvSpec]
    policy: TrunkPolicy
    now: int
    days: int = WINDOW_DAYS
    github: GitHubFacts = field(default_factory=GitHubFacts)


def _kind(subject: str) -> DeployKind:
    if is_rollback_commit(subject):
        return DeployKind.ROLLBACK
    if subject.startswith(_HOTFIX):
        return DeployKind.HOTFIX
    return DeployKind.DELIVERY


def _deploys(
    repo: GitRepo, timeline: Sequence[tuple[str, int, str]], production: Sequence[str]
) -> list[Deploy]:
    """Commits da janela que mudam algum digest de um ambiente de produção."""
    if not timeline:
        return []
    parents = repo.parents(timeline[0][0])
    previous = {
        env: digests_in(GitTree(repo, parents[0]), env) if parents else {} for env in production
    }
    found: list[Deploy] = []
    for sha, at, subject in timeline:
        tree = GitTree(repo, sha)
        for env in production:
            now = digests_in(tree, env)
            if now != previous[env]:
                found.append(Deploy(sha, at, _kind(subject), env))
            previous[env] = now
    return found


def _arrival(
    reader: TrailReader, change: tuple[str, int], targets: frozenset[str], deploys: Sequence[Deploy]
) -> int | None:
    commit, merged = change
    return next(
        (d.at for d in deploys if d.at >= merged and reader.has(d.commit, d.env, commit, targets)),
        None,
    )


def _changes(
    request: MetricsRequest, timeline: Sequence[tuple[str, int, str]], deploys: Sequence[Deploy]
) -> list[Change]:
    repo, reader, gh = request.repo, TrailReader(request.repo), request.github
    found: list[Change] = []
    for sha, at, subject in timeline:
        number = code_pr_number(subject)
        if number is None:
            continue
        parents = repo.parents(sha)
        lines = (
            counted_lines(repo.numstat(parents[0], sha), request.policy.ignore) if parents else 0
        )
        targets = reader.touched(sha)
        parent_state = gh.state(parents[0]) if gh.state and parents else None
        found.append(
            Change(
                pr=number,
                commit=sha,
                title=subject.rsplit(" (#", 1)[0],
                merged=at,
                lines=lines,
                production=_arrival(reader, (sha, at), targets, deploys) if targets else None,
                images=bool(targets),
                started=gh.started(number) if gh.started else None,
                main_red=None if parent_state in {None, "pending"} else parent_state != "success",
            )
        )
    return found


def _stats(found: Stats, unit: str) -> dict[str, Any]:
    return {"mediana": found.median, "p90": found.p90, "amostras": found.count, "unidade": unit}


def _iso(at: int) -> str:
    return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _trunk(
    request: MetricsRequest, changes: Sequence[Change], timeline: Sequence[tuple[str, int, str]]
) -> dict[str, Any]:
    gh = request.github
    blocked: dict[str, int] = {"TBD001": 0, "TBD002": 0, "TBD003": 0}
    for change in changes:
        for rule in would_block(change, request.policy):
            blocked[rule] += 1
    points = [(at, gh.state(sha)) for sha, at, _ in timeline] if gh.state else []
    ages = [float(c.age_days) for c in changes if c.age_days is not None]
    return {
        "prs": len(changes),
        "pr_linhas": _stats(stats(float(c.lines) for c in changes), "linhas"),
        "branch_idade": _stats(stats(ages), "dias") if gh.started else None,
        "main_verde_percentual": green_share(points, request.now) if gh.state else None,
        "teriam_bloqueado": blocked,
        "limites": {
            "branch_idade_max_dias": request.policy.max_days,
            "pr_linhas_max": request.policy.max_lines,
            "modo": request.policy.mode.value,
            "main_vermelha": request.policy.red_main.value,
        },
    }


def metrics_doc(request: MetricsRequest) -> dict[str, Any]:
    """O documento ``hermes-metricas.json``."""
    since = request.now - request.days * _DAY
    timeline = request.repo.timeline(request.rev, since)[-MAX_COMMITS:]
    production = [e.name for e in request.envs if e.production]
    deploys = _deploys(request.repo, timeline, production)
    changes = _changes(request, timeline, deploys)
    fixes, deliveries = failure_rate(deploys)
    weeks = request.days / 7
    start = timeline[0][1] if len(timeline) == MAX_COMMITS else since
    return {
        "versao": 1,
        "gerado_em": _iso(request.now),
        "janela": {"dias": request.days, "de": _iso(start), "ate": _iso(request.now)},
        "producao": production,
        "dora": {
            "lead_time": _stats(
                stats(c.lead_hours for c in changes if c.lead_hours is not None), "horas"
            ),
            "deploys": {"entregas": deliveries, "por_semana": round(deliveries / weeks, 1)},
            "taxa_falha": {
                "correcoes": fixes,
                "entregas": deliveries,
                "percentual": round(100 * fixes / deliveries, 1) if deliveries else None,
            },
            "mttr": _stats(stats(restore_times(deploys)), "horas"),
        },
        "trunk": _trunk(request, changes, timeline),
        "mudancas": [_change_doc(c, request.policy) for c in reversed(changes)],
        "producao_eventos": [
            {"commit": d.commit, "em": _iso(d.at), "tipo": d.kind.value, "ambiente": d.env}
            for d in reversed(deploys)
        ],
    }


def _change_doc(change: Change, policy: TrunkPolicy) -> dict[str, Any]:
    lead = change.lead_hours
    return {
        "pr": change.pr,
        "commit": change.commit,
        "titulo": change.title,
        "merge": _iso(change.merged),
        "producao": _iso(change.production) if change.production is not None else None,
        "lead_time_horas": round(lead, 1) if lead is not None else None,
        "muda_imagem": change.images,
        "linhas": change.lines,
        "branch_idade_dias": change.age_days,
        "main_vermelha": change.main_red,
        "teria_bloqueado": sorted(would_block(change, policy)),
    }


def _num(value: Any, unit: str) -> str:
    return "—" if value is None else f"{value} {unit}"


def metrics_text(brand: Brand, doc: Mapping[str, Any]) -> str:
    """Resumo em markdown (terminal ou resumo do job)."""
    dora, trunk = doc["dora"], doc["trunk"]
    lead, mttr, rate = dora["lead_time"], dora["mttr"], dora["taxa_falha"]
    rows = [
        [
            "Lead time (merge → produção)",
            _num(lead["mediana"], "h"),
            _num(lead["p90"], "h"),
            str(lead["amostras"]),
        ],
        [
            "Entregas em produção",
            f"{dora['deploys']['por_semana']}/semana",
            "—",
            str(dora["deploys"]["entregas"]),
        ],
        ["Taxa de falha", _num(rate["percentual"], "%"), "—", f"{rate['correcoes']} correção(ões)"],
        ["MTTR", _num(mttr["mediana"], "h"), _num(mttr["p90"], "h"), str(mttr["amostras"])],
    ]
    size, age = trunk["pr_linhas"], trunk["branch_idade"]
    blocked = trunk["teriam_bloqueado"]
    trunk_rows = [
        [
            "Tamanho do PR",
            _num(size["mediana"], "linhas"),
            _num(size["p90"], "linhas"),
            str(size["amostras"]),
        ],
        [
            "Idade da branch",
            _num(age and age["mediana"], "dias"),
            _num(age and age["p90"], "dias"),
            str(age["amostras"]) if age else "—",
        ],
        ["Main verde", _num(trunk["main_verde_percentual"], "% do tempo"), "—", "—"],
    ]
    janela = doc["janela"]
    sections = [
        f"Janela: **{janela['dias']} dias** · produção: {', '.join(doc['producao']) or '—'}",
        "**DORA**",
        table(["Métrica", "Mediana", "p90", "Amostras"], rows),
        "**Trunk-based**",
        table(["Indicador", "Mediana", "p90", "Amostras"], trunk_rows),
        "Teriam sido bloqueados com `trunk.modo: block`: "
        f"TBD001 {blocked['TBD001']} · TBD002 {blocked['TBD002']} · TBD003 {blocked['TBD003']} "
        f"(de {trunk['prs']} PRs)",
    ]
    return document(brand, "Métricas de entrega", sections, kicker=f"até {janela['ate']}")
