"""Entrega de ponta a ponta: git real, GitHub em memória e execuções em qualquer ordem.

Falso: GitHub (``FakeHub``), o build (digest = hash do conteúdo) e o smoke. Real: git, plano,
quarentena, estado da main e tudo o que decide e escreve a entrega.
"""

import atexit
import hashlib
import shutil
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import date
from functools import lru_cache, partial
from pathlib import Path
from tempfile import mkdtemp
from types import SimpleNamespace
from typing import Any

from hermes.adapters.git import GitRepo
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.github_releases import Releases
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import parse_contract
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.contracts.report import Artifact
from hermes.domain.ci_event import EventFacts
from hermes.domain.overlay_images import ImageRef
from hermes.domain.promotion import overlay_path
from hermes.services.candidate import ReleaseContext
from hermes.services.catch_up import CatchUp, catch_up
from hermes.services.main_state import MainState
from hermes.services.on_demand import OnDemandResult, promote_on_demand
from hermes.services.open_prs import OpenPr, open_family
from hermes.services.overlays import digests_in
from hermes.services.planning import PlanPolicy, make_plan
from hermes.services.promote import PromoteHooks, PromoteInput, env_specs, promote
from hermes.services.quarantine import load_quarantine
from hermes.services.release import TagLookup, tag_lookup
from hermes.services.rollback import RollbackRequest, open_rollback
from hermes.services.smoke import SmokeResult
from tests.integration.test_cli import commit, git, write
from tests.unit.fake_hub import REPO, FakeHub

HERMES_YML = """version: 2
produto: loja
ciclo:
  ambientes:
    - {nome: dev, automatico: true, smoke: true}
    - {nome: homolog, promove_de: dev}
    - {nome: prod, promove_de: homolog, producao: true, aprovadores: [ana]}
seguranca: {nivel: wood}
engine: {ref: hermes/v0.32.0}
"""
TARGETS = ("loja", "pix", "web")


def digest_of(content: str) -> str:
    return "sha256:" + hashlib.sha256(content.encode()).hexdigest()


class Hub(FakeHub):
    """FakeHub com revisões, o PR de cada commit, as tags de versão (``tags``) e comentários."""

    def comments(self, number: int) -> list[dict[str, Any]]:
        """Comentários do PR ``number``."""
        return self.__dict__.setdefault("_comments", {}).setdefault(number, [])

    def call(self, method: str, path: str, body: Any = None) -> Any:
        route = path.split("?", 1)[0].removeprefix(f"/repos/{REPO}")
        if method == "POST" and route.startswith("/issues/") and route.endswith("/comments"):
            found = self.comments(int(route.split("/")[2]))
            found.append({"id": int(route.split("/")[2]) * 1000 + len(found), "body": body["body"]})
            self.writes.append((method, path))
            return {}
        if method == "PATCH" and route.startswith("/issues/comments/"):
            wanted = int(route.rsplit("/", 1)[1])
            for comment in self.comments(wanted // 1000):
                if comment["id"] == wanted:
                    comment["body"] = body["body"]
            self.writes.append((method, path))
            return {}
        return super().call(method, path, body)

    def get(self, path: str) -> Any:
        route = path.split("?", 1)[0].removeprefix(f"/repos/{REPO}")
        if route.startswith("/issues/") and route.endswith("/comments"):
            return self.comments(int(route.split("/")[2]))
        if route.startswith("/git/ref/tags/"):
            sha = self.__dict__.get("tags", {}).get(route.removeprefix("/git/ref/tags/"))
            return {"object": {"sha": sha}} if sha else None
        if route.endswith("/reviews"):
            if int(route.split("/")[2]) in self.unapproved:
                return []
            return [{"user": {"login": "ana"}, "state": "APPROVED", "commit_id": "h"}]
        if route.startswith("/commits/") and route.endswith("/pulls"):
            return self.by_commit.get(route.split("/")[2], [])
        return super().get(path)


@dataclass
class World:
    root: Path
    hub: Hub = field(default_factory=Hub)
    broken: set[str] = field(default_factory=set)
    """Digests que falham no smoke."""
    done: set[str] = field(default_factory=set)
    """Commits cuja execução de entrega terminou."""
    smoked: list[str] = field(default_factory=list)

    @property
    def repo(self) -> GitRepo:
        return GitRepo(self.root)

    @property
    def prs(self) -> PullRequests:
        return PullRequests(self.hub, REPO)

    @property
    def tip(self) -> str:
        return git(self.root, "rev-parse", "HEAD")

    @property
    def tags(self) -> TagLookup:
        """Tags de versão pela API (``hub.tags``), como na entrega real."""
        return tag_lookup(Releases(self.hub, REPO), self.repo)

    @property
    def config(self) -> HermesRepoConfig:
        return parse_contract((self.root / "hermes.yml").read_text(), "h", HermesRepoConfig)

    def push(self, message: str, **code: str | None) -> str:
        """Commit de código na main (``loja="v2"`` muda o target; ``None`` apaga)."""
        for target, text in code.items():
            folder = self.root / "apps" / "backend" / target
            if text is None:
                git(self.root, "rm", "-qr", str(folder))
                continue
            for name, body in (("pom.xml", "<x/>"), ("Dockerfile", "FROM x"), ("src.java", text)):
                write(self.root, f"apps/backend/{target}/{name}", body)
        return commit(self.root, message)

    def sync(self) -> None:
        files = Worktree(self.root).list_files()
        self.hub.__dict__["main"] = {p: (self.root / p).read_text() for p in files}

    def merge(self, number: int) -> str:
        """Mergeia o PR (squash com o título); devolve o commit."""
        self.sync()
        pr = self.hub._pull(number)
        for path, text in self.hub.merge(number).items():
            if text is None:
                (self.root / path).unlink()
            else:
                write(self.root, path, text)
        sha = commit(self.root, f"{pr['title']} (#{number})")
        pr["merge_commit_sha"] = sha
        self.hub.by_commit[sha] = [pr]
        self.sync()
        return sha

    def report(self, sha: str) -> Any:
        parent = self.repo.parents(sha)
        base = parent[0] if parent else None
        policy = PlanPolicy(trusted=True, resume=True)
        plan = make_plan(self.repo, base, sha, date.today(), policy).plan
        artifacts = tuple(
            Artifact(
                target=t.id,
                image=f"ghcr.io/acme/{t.id}",
                digest=digest_of(str(t.content_hash)),
                signed=True,
                content_hash=t.content_hash,
                version="1.0.0",
            )
            for t in plan.targets
            if t.selected
        )
        run = SimpleNamespace(sha=sha, url=f"https://ci/{sha[:7]}")
        return SimpleNamespace(plan=plan, artifacts=artifacts, run=run)

    def data(self, sha: str, tip: str | None = None) -> PromoteInput:
        parents = self.repo.parents(sha)
        facts = EventFacts("push", sha, parents[0] if parents else None, trusted=True)
        changed = self.repo.commit_files(sha)
        state = MainState(self.repo, sha, tip or self.tip)
        return PromoteInput(
            self.config,
            facts,
            self.report(sha),
            changed,
            "main",
            self.repo.subject(sha),
            state=state,
            quarantine=load_quarantine(self.repo, state.tip),
            tags=self.tags,
        )

    def hooks(self, tip: str) -> PromoteHooks:
        def smoke(env: str, digests: dict[str, ImageRef]) -> list[SmokeResult]:
            self.smoked += [f"{t}@{env}" for t in sorted(digests)]
            return [SmokeResult(t, d not in self.broken, "x") for t, (_, d, _) in digests.items()]

        def rollback(env: Any, targets: list[str], reason: str) -> list[str]:
            found = load_quarantine(self.repo, tip)
            req = RollbackRequest(env, targets, reason, tip, "main", quarantine=found)
            return open_rollback(self.prs, self.repo, req)

        return PromoteHooks(smoke, rollback, delivered=self.done.__contains__)

    def run(self, sha: str, tip: str | None = None) -> list[str]:
        """O job de entrega do push ``sha``, com a ponta ``tip`` que ele enxerga."""
        self.sync()
        data = self.data(sha, tip)
        assert data.state is not None
        tree, hooks = data.state.tree, self.hooks(data.state.tip)
        lines = promote(self.prs, tree, data, hooks)
        ask = CatchUp(lambda c: self.prs.check_state(c, "Hermes CI"))
        lines += catch_up(self.prs, tree, data, hooks, ask)
        self.done.add(sha)
        return lines

    def dispatch(self, env: str, *targets: str, by: str = "") -> OnDemandResult:
        """``hermes promote --ambiente``, pedido por ``by``."""
        self.sync()
        prs = replace(self.prs, requested_by=(by,) if by else ())
        state = MainState(self.repo, self.tip, self.tip)
        ctx = ReleaseContext(
            self.tip,
            "main",
            targets=targets,
            state=state,
            quarantine=load_quarantine(self.repo, self.tip),
            tags=self.tags,
        )
        return promote_on_demand(prs, state.tree, self.config, ctx, env)

    def rollback(
        self, env: str, *targets: str, digest: str | None = None, by: str = ""
    ) -> list[str]:
        """``hermes rollback``."""
        self.sync()
        spec = next(e for e in env_specs(self.config) if e.name == env)
        found = load_quarantine(self.repo, self.tip)
        req = RollbackRequest(spec, targets, "quebrou", self.tip, "main", quarantine=found)
        prs = replace(self.prs, requested_by=(by,) if by else ())
        return open_rollback(prs, self.repo, replace(req, digest=digest))

    def open(self, family: str) -> list[OpenPr]:
        return open_family(self.prs, family)

    def open_any(self) -> list[OpenPr]:
        """Todos os PRs abertos."""
        pulls = [p for p in self.hub.pulls if p["state"] == "open"]
        found = ((p["number"], p["head"]["ref"]) for p in pulls)
        return [
            OpenPr(n, b, self.prs.changed_paths(n), partial(self.prs.files_at, n, b))
            for n, b in found
        ]

    def promotion(self, env: str) -> OpenPr:
        """A única promoção aberta para o ambiente."""
        [found] = self.open(f"hermes/promover-{env}-")
        return found

    def body(self, number: int) -> str:
        return str(self.hub._pull(number).get("body", ""))

    def deployed(self, env: str) -> dict[str, str]:
        return {t: ref.digest for t, ref in digests_in(Worktree(self.root), env).items()}

    def built(self, target: str, sha: str | None = None) -> str:
        """Digest que o build do target dá no commit."""
        plan = make_plan(self.repo, None, sha or self.tip, date.today()).plan
        return digest_of(str(next(t.content_hash for t in plan.targets if t.id == target)))

    def deliver(self, env: str, number: int | None = None) -> str:
        """Mergeia a promoção aberta e roda a entrega do merge."""
        sha = self.merge(number or self.promotion(env).number)
        self.run(sha)
        return sha


@lru_cache(maxsize=1)
def _template() -> World:
    world = _first_world(Path(mkdtemp(prefix="hermes-mundo-")))
    atexit.register(shutil.rmtree, world.root, ignore_errors=True)
    return world


def new_world(root: Path) -> World:
    """Cópia do mundo inicial: montar o repositório uma vez só."""
    template = _template()
    shutil.copytree(template.root, root, dirs_exist_ok=True)
    world = World(root)
    world.hub.__dict__.update(deepcopy(template.hub.__dict__))
    return world


def _first_world(root: Path) -> World:
    """Repositório com três targets já entregues em dev e homolog."""
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "dev@example.com")
    git(root, "config", "user.name", "dev")
    write(root, "hermes.yml", HERMES_YML)
    world = World(root)
    world.hub.__dict__.update(by_commit={}, unapproved=set())
    first = world.push("feat: começo", **dict.fromkeys(TARGETS, "v1"))
    world.run(first)
    world.deliver("dev")
    world.deliver("homolog")
    return world


def overlay(target: str, env: str) -> str:
    return overlay_path(target, env)
