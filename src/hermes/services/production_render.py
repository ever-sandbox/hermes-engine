"""O que o PR muda no que cada ambiente **roda**: render do Kustomize na base e no head.

Um arquivo da base, de um componente ou de um patch muda a produção sem tocar no overlay. Aqui o
overlay é renderizado dos dois lados; se a saída difere, o PR mexe no ambiente e valem as mesmas
regras de um PR de promoção (PRD001, ENV001, REL002, SIG002 e CFG011; ADR 0029).

Custo: overlay com o mesmo alcance (``services/render_scope``) dos dois lados não é renderizado.
PR que não toca em manifesto não abre contêiner.
"""

import asyncio
import tempfile
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from hermes.adapters.containers import RunResult, session
from hermes.adapters.git import GitRepo
from hermes.adapters.worktree import write_files
from hermes.adapters.yaml_loader import ContractError, load_all_yaml
from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.kustomize import structure_finding
from hermes.domain.logs import summarize_log
from hermes.domain.promotion import parse_overlay_path
from hermes.domain.rendered import (
    image_finding,
    migration_marker_finding,
    pinned,
    rendered_images,
)
from hermes.services.infra import infra_finding
from hermes.services.render_scope import OverlayScope, Revision

__all__ = [
    "RenderOutcome",
    "RenderRequest",
    "RenderedRef",
    "Renderer",
    "kustomize_renderer",
    "production_render",
]

Renderer = Callable[[Path, Sequence[str]], dict[str, RunResult]]
"""(pasta com ``base/`` e ``head/``, diretórios) -> resultado de cada ``kustomize build``."""


@dataclass(frozen=True)
class RenderedRef:
    """Imagem que o PR põe num overlay de produção."""

    target: str
    env: str
    image: str
    digest: str


@dataclass(frozen=True)
class RenderRequest:
    """Revisões comparadas e o que conferir. ``base`` é o estado do ambiente antes do PR."""

    base: str
    head: str
    production: Collection[str]
    frozen: Collection[str] = ()
    registry: str | None = None


@dataclass(frozen=True)
class RenderOutcome:
    """Overlays cujo render muda, imagens novas em produção e os achados."""

    touched: tuple[tuple[str, str], ...] = ()
    """(diretório do overlay, ambiente)."""
    refs: tuple[RenderedRef, ...] = ()
    findings: tuple[Finding, ...] = ()

    @property
    def environments(self) -> frozenset[str]:
        """Ambientes cujo render muda."""
        return frozenset(env for _, env in self.touched)

    @property
    def verify(self) -> tuple[tuple[str, str], ...]:
        """(alvo, imagem@digest) para a conferência de assinatura (SIG002)."""
        return tuple((r.target, f"{r.image}@{r.digest}") for r in self.refs)


@dataclass(frozen=True)
class _Overlay:
    directory: str
    target: str
    env: str
    base: OverlayScope | None
    head: OverlayScope | None


def _overlays(base: Revision, head: Revision, envs: Collection[str]) -> list[_Overlay]:
    """Overlays dos ambientes com alcance diferente entre a base e o head."""
    found: dict[str, tuple[str, str]] = {}
    for path in (*base.files, *head.files):
        parsed = parse_overlay_path(path)
        if parsed is not None and parsed[1] in envs:
            found["/".join(path.split("/")[:6])] = parsed
    overlays = [
        _Overlay(directory, target, env, base.scope(directory), head.scope(directory))
        for directory, (target, env) in sorted(found.items())
    ]
    return [
        o for o in overlays if o.base is None or o.head is None or o.base.entries != o.head.entries
    ]


class _KustomizeRunner(Protocol):
    async def render_overlay(self, directory: str) -> RunResult: ...


async def _render_all(runner: _KustomizeRunner, directories: Sequence[str]) -> dict[str, RunResult]:
    results = await asyncio.gather(*(runner.render_overlay(d) for d in directories))
    return dict(zip(directories, results, strict=True))


def kustomize_renderer(root: Path, directories: Sequence[str]) -> dict[str, RunResult]:
    """Renderiza em contêiner, numa sessão só."""

    async def go() -> dict[str, RunResult]:
        async with session(root) as runner:
            return await _render_all(runner, directories)

    return asyncio.run(go())


def _render(
    base: Revision, head: Revision, overlays: Sequence[_Overlay], renderer: Renderer
) -> dict[str, RunResult]:
    wanted: list[str] = []
    with tempfile.TemporaryDirectory(prefix="hermes-render-") as name:
        root = Path(name)
        for side, revision in (("base", base), ("head", head)):
            for overlay in overlays:
                scope: OverlayScope | None = getattr(overlay, side)
                # Na base, problema de estrutura é passado: basta o render falhar.
                if scope is None or (side == "head" and scope.problems):
                    continue
                write_files(root / side, revision.contents(scope))
                wanted.append(f"{side}/{overlay.directory}")
        return renderer(root, wanted) if wanted else {}


def _failure(overlay: _Overlay, result: RunResult) -> Finding:
    if result.infra:
        return infra_finding(f"render de {overlay.directory}", result.log)
    return Finding(
        "CFG010",
        Severity.BLOCK,
        FindingClass.VALIDATION,
        f"{overlay.directory}: o overlay não renderiza com `kustomize build`:\n"
        + summarize_log(result.log),
        f"Rode `kustomize build {overlay.directory}` localmente; o trecho do log diz o recurso "
        "inválido. Overlay gerado pelo Hermes? Não edite à mão: rode a promoção de novo.",
        overlay.directory,
        waivable=False,
    )


def _images(text: str | None, directory: str) -> list[str]:
    return rendered_images(load_all_yaml(text or "", directory))


def _judge(
    overlay: _Overlay, before: RunResult | None, after: RunResult, request: RenderRequest
) -> RenderOutcome:
    """Achados e imagens novas de um overlay de produção cujo render mudou."""
    where = overlay.directory
    try:
        docs = load_all_yaml(after.report or "", where)
    except ContractError as exc:
        return RenderOutcome(findings=(structure_finding(where, f"render ilegível: {exc}"),))
    now = rendered_images(docs)
    try:
        old = set(_images(before.report, where)) if before is not None and before.ok else set()
    except ContractError:
        old = set()
    problems = {i: image_finding(where, i, request.registry) for i in now}
    findings = [f for f in problems.values() if f is not None]
    marker = migration_marker_finding(where, docs)
    findings += [marker] if marker is not None else []
    # Imagem já recusada não segue: nada é consultado num registry que o PR escolheu.
    refs = [
        RenderedRef(overlay.target, overlay.env, *found)
        for i in now
        if i not in old and problems[i] is None and (found := pinned(i)) is not None
    ]
    return RenderOutcome(refs=tuple(refs), findings=tuple(findings))


def _compare(
    overlay: _Overlay, results: dict[str, RunResult], request: RenderRequest
) -> RenderOutcome:
    production = overlay.env in request.production
    touched = ((overlay.directory, overlay.env),)
    before = results.get(f"base/{overlay.directory}")
    after = results.get(f"head/{overlay.directory}")
    # Texto, não YAML interpretado: `on` e `"on"` são o mesmo YAML 1.2, mas não no cluster.
    if before and after and before.ok and after.ok and before.report == after.report:
        return RenderOutcome()
    down = [r for r in (before, after) if r is not None and r.infra]
    if down:
        return RenderOutcome(touched, findings=(_failure(overlay, down[0]),))
    if not production or overlay.head is None:  # sem overlay no head: foi removido
        return RenderOutcome(touched)
    if after is None:
        found = tuple(structure_finding(overlay.directory, p) for p in overlay.head.problems)
        return RenderOutcome(touched, findings=found)
    if not after.ok:
        return RenderOutcome(touched, findings=(_failure(overlay, after),))
    return replace(_judge(overlay, before, after, request), touched=touched)


def production_render(
    repo: GitRepo, request: RenderRequest, renderer: Renderer | None = kustomize_renderer
) -> RenderOutcome:
    """Compara os ambientes de produção (e os congelados). Sem ``renderer`` (sem contêiner),
    qualquer mudança no alcance conta como mudança do ambiente."""
    base, head = Revision(repo, request.base), Revision(repo, request.head)
    overlays = _overlays(base, head, {*request.production, *request.frozen})
    if renderer is None:
        return RenderOutcome(tuple((o.directory, o.env) for o in overlays))
    results = _render(base, head, overlays, renderer)
    outcomes = [_compare(o, results, request) for o in overlays]
    return RenderOutcome(
        tuple(t for o in outcomes for t in o.touched),
        tuple(r for o in outcomes for r in o.refs),
        tuple(f for o in outcomes for f in o.findings),
    )
