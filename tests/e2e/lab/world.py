"""Um mundo: o "GitHub", o registry e as pessoas, com as ações de um dia de trabalho."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from hermes.adapters.yaml_loader import load_yaml
from hermes.domain.branch_protection import desired_lines_ruleset
from hermes.domain.org_setup import GovernanceSpec, desired_ruleset
from hermes.domain.promotion import overlay_path
from tests.e2e.lab import example
from tests.e2e.lab.api import Api
from tests.e2e.lab.containers import Lab
from tests.e2e.lab.hub import CHECK, REPO, Hub, Json
from tests.e2e.lab.permissions import Token
from tests.e2e.lab.pki import Authority, Claims
from tests.e2e.lab.server import Gateway
from tests.e2e.lab.workflow import Kill, Platform, Run, Runner, load

APP = "hermes-entrega[bot]"
READER = "hermes-leitura[bot]"
_READER_ID = "Iv1.leitura"
CALLER = ".github/workflows/hermes.yml"
ENVS = ("dev", "homolog", "prod")
_PASS = ("PATH", "HOME", "XDG_RUNTIME_DIR", "DOCKER_HOST", "DBUS_SESSION_BUS_ADDRESS", "LANG")
_SPEC = GovernanceSpec(0, False, True)


@dataclass
class World:
    """Ponto de entrada dos cenários."""

    lab: Lab
    hub: Hub
    gateway: Gateway
    authority: Authority
    runs: Path
    app: bool = True
    """A App Hermes Entrega está configurada? (senão, o PAT de reserva)"""
    reader: bool = False
    """A App Hermes Leitura está configurada?"""
    history: list[Run] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.runs.mkdir(parents=True, exist_ok=True)
        self.api = Api(self.hub)
        self.gateway.api = self.api
        self.gateway.writes.clear()
        self.gateway.cards.clear()
        self.gateway.before_write = self.gateway.after_write = None

    @property
    def registry(self) -> str:
        """Prefixo das imagens na org."""
        return f"{self.lab.address}/acme"

    def found(self, lines: bool = False, org: str = "") -> "World":
        """Cria a org e o repositório de exemplo."""
        self.hub.create()
        self.hub.rules = {
            "main": desired_ruleset(_SPEC)["rules"],
            "release/": desired_lines_ruleset(_SPEC)["rules"],
        }
        self.hub.publish_org(example.org_text(self.registry, org))
        files = example.first_files(self.runs / "inicio", self.registry, lines)
        sha = self.hub.repo.commit_files(None, dict(files), "chore: começo", "ana")
        self.hub.move("refs/heads/main", sha, "ana")
        return self

    # ------------------------------------------------------------------ plataforma

    def _token(self, login: str, permissions: Mapping[str, str], kind: str, actions: bool) -> str:
        value = f"{kind}{self.hub.next_id():08d}e2e"
        self.api.tokens[value] = Token(value, login, dict(permissions), actions)
        return value

    def _job_token(self, run: Run, permissions: Mapping[str, str]) -> str:
        value = self._token("github-actions[bot]", permissions, "ghs_", True)
        # Só job com ``packages`` entra no registry.
        self.lab.allow({run.actor: value} if permissions.get("packages") else {})
        return value

    def _app_token(self, given: Mapping[str, str]) -> str | None:
        names = {k.removeprefix("permission-"): v for k, v in given.items()}
        granted = {k: v for k, v in names.items() if k in ("contents", "pull-requests", "members")}
        if given.get("client-id") != _READER_ID:
            return self._token(APP, granted, "ghs_", False)
        value = self._token(READER, granted, "ghs_", False)
        repos = frozenset(given.get("repositories", "loja").split(","))
        token = self.api.tokens[value]
        self.api.tokens[value] = Token(value, token.login, token.permissions, False, repos)
        return value

    def _signing_token(self, run: Run, workflow: str) -> str:
        claims = Claims(workflow, REPO, run.ref, run.event)
        return self.authority.signing_token(claims, f"{run.id}-{run.attempt}")

    def platform(self) -> Platform:
        variables = {"HERMES_REGISTRY": self.registry}
        secrets = {"HERMES_TEAMS_WEBHOOK": "https://teams.acme.example/hook"}
        if self.reader:
            variables["HERMES_LEITURA_CLIENT_ID"] = _READER_ID
            secrets["HERMES_LEITURA_CHAVE"] = "chave de leitura"
        if self.app:
            variables["HERMES_ENTREGA_CLIENT_ID"] = "Iv1.e2e"
            secrets["HERMES_ENTREGA_CHAVE"] = "chave"
        else:
            granted = {"contents": "write", "pull-requests": "write", "members": "read"}
            secrets["HERMES_PAT"] = self._token("ana", granted, "ghp_", False)
        base = {name: os.environ[name] for name in _PASS if name in os.environ}
        env = base | self.lab.dagger_env() | self.gateway.env()
        env |= {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
        return Platform(
            variables,
            secrets,
            env,
            self._checkout,
            self._job_token,
            self._app_token,
            self._signing_token,
            lambda token: self.api.tokens.pop(token, None),
        )

    def _checkout(self, work: Path, run: Run, full: bool) -> None:
        """Como o actions/checkout: HEAD solto no commit do evento, ``origin`` de verdade."""
        env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null"}

        def git(*args: str) -> None:
            subprocess.run(
                ["git", "-C", str(work), *args], check=True, capture_output=True, env=env
            )

        git("init", "-q")
        git("remote", "add", "origin", f"file://{self.hub.repo.path}")
        depth = [] if full else ["--depth", "1"]
        every = ["+refs/heads/*:refs/remotes/origin/*", "+refs/tags/*:refs/tags/*"] if full else []
        git("fetch", "-q", "--no-tags", *depth, "origin", *every, f"+{run.sha}:refs/e2e/head")
        git("checkout", "-q", "--detach", "refs/e2e/head")

    # ------------------------------------------------------------------ execuções

    def start(self, event: str, payload: Json, sha: str, ref: str, actor: str, **extra: str) -> Run:
        """Prepara a execução do caller que reage ao evento."""
        number = len(self.history) + 1
        caller = extra.pop("caller", CALLER)
        text = self.hub.repo.read(sha, caller)
        assert text is not None, caller
        payload = {**payload, "repository": {"default_branch": "main", "full_name": REPO}}
        folder = self.runs / f"{number:03d}-{event}"
        folder.mkdir()
        run = Run(number, event, payload, sha, ref, actor, folder, text, dict(extra))
        assert _listens(text, event, ref), f"{caller} não reage a {event} em {ref}"
        self.history.append(run)
        return run

    def execute(self, run: Run, kill: Kill | None = None, only: set[str] | None = None) -> Run:
        """Roda (ou reexecuta) uma execução."""
        return Runner(self.platform(), run, kill).execute(only)

    def rerun_failed(self, run: Run) -> Run:
        """ "Re-run failed jobs": os que falharam e tudo o que depende deles."""
        again = {n for n, j in run.jobs.items() if j.result not in ("success", "skipped")}
        workflow = load((Path(__file__).resolve().parents[3] / _ci(run)).read_text())["jobs"]
        for _ in workflow:
            again |= {n for n, j in workflow.items() if again & set(j.get("needs", []))}
        return self.execute(run, only=again)

    def ci(self, number: int, action: str = "synchronize") -> Run:
        """Evento ``pull_request`` do PR (na junção dele com a base)."""
        pr = self.hub.pull(number)
        merge = self.hub.merge_ref(pr)
        payload = {"action": action, "number": number, "pull_request": self.hub.view(pr)}
        ref = f"refs/pull/{number}/merge"
        return self.execute(self.start("pull_request", payload, merge, ref, pr["user"]))

    def queued(self, number: int) -> Run:
        """Evento ``merge_group``: a fila testa o squash sobre a ponta."""
        pr = self.hub.pull(number)
        ref, sha, base = self.hub.queue_group(number)
        group = {"head_sha": sha, "head_ref": ref, "base_sha": base}
        group["base_ref"] = f"refs/heads/{pr['base']}"
        actor = "github-merge-queue[bot]"
        return self.execute(self.start("merge_group", {"merge_group": group}, sha, ref, actor))

    def pushed(self, sha: str, branch: str = "main", before: str | None = None) -> Run:
        """Prepara a execução do push (sem rodar)."""
        parents = self.hub.repo.parents(sha)
        base = before or (parents[0] if parents else "0" * 40)
        ref = f"refs/heads/{branch}"
        payload = {"ref": ref, "before": base, "after": sha}
        return self.start("push", payload, sha, ref, "github-merge-queue[bot]")

    def push(self, sha: str, kill: Kill | None = None) -> Run:
        """Evento de push na main, até o fim."""
        return self.execute(self.pushed(sha), kill)

    def dispatch(self, caller: str, actor: str, **inputs: str) -> Run:
        """Disparo manual (Actions -> Run workflow) na main."""
        path = f".github/workflows/{caller}.yml"
        tip = self.hub.repo.must("refs/heads/main")
        payload = {"ref": "refs/heads/main", "inputs": inputs}
        run = self.start(
            "workflow_dispatch", payload, tip, "refs/heads/main", actor, caller=path, **inputs
        )
        return self.execute(run)

    # ------------------------------------------------------------------ pessoas

    def change(
        self,
        branch: str,
        title: str,
        files: Mapping[str, str | None],
        author: str = "ana",
        base: str = "main",
        body: str = "",
    ) -> int:
        """Branch com um commit e o PR dela; devolve o número."""
        self.hub.push(branch, dict(files), title, author, base)
        return int(self.hub.open_pull(branch, base, title, body, author)["number"])

    def enter(self, number: int) -> str:
        """PR pela fila, com CI de verdade; devolve o commit na main."""
        run = self.queued(number)
        assert run.ok, run.log()
        assert self.hub.check(run.sha) == "success"
        return self._land(number, run.sha)

    def skip_queue(self, number: int) -> str:
        """PR na main sem rodar o CI (o cenário não é sobre ele): só o git e o status."""
        _, sha, _ = self.hub.queue_group(number)
        for commit in (sha, self.hub.head_sha(self.hub.pull(number))):
            status = {"context": CHECK, "state": "success"}
            self.hub.state["statuses"].setdefault(commit, []).append(status)
        return self._land(number, sha)

    def _land(self, number: int, sha: str) -> str:
        pr = self.hub.pull(number)
        self.hub.land(number, sha)
        for ref in (f"refs/heads/{pr['branch']}", *self.hub.repo.refs(_QUEUE)):
            if self.hub.repo.rev(ref):
                self.hub.move(ref, None, "web-flow")
        return sha

    def commit(
        self, title: str, files: Mapping[str, str | None], author: str = "ana", run: bool = True
    ) -> str:
        """Mudança de código na main sem CI de PR; com ``run``, a execução do push."""
        branch = f"trab/{len(self.hub.state['pulls']) + 1}"
        sha = self.skip_queue(self.change(branch, title, files, author))
        if run:
            found = self.push(sha)
            assert found.ok, found.log()
        return sha

    def die_at(self, job: str, pattern: str, nth: int = 1, after: bool = False) -> Kill:
        """Mata o job na enésima escrita que casa com ``pattern`` (``MÉTODO rota``), antes ou
        depois de o GitHub a ter feito. A resposta nunca chega."""
        struck, seen = threading.Event(), [0]

        def observer(method: str, target: str) -> bool:
            if struck.is_set() or not re.search(pattern, f"{method} {target}"):
                return False
            seen[0] += 1
            if seen[0] < nth:
                return False
            struck.set()
            time.sleep(0.5)
            return True

        self.gateway.before_write = None if after else observer
        self.gateway.after_write = observer if after else None
        return Kill(job, struck.is_set)

    def cli(self, *args: str) -> str:
        """Comando do Hermes rodado por uma pessoa, num clone da main (fora do Actions)."""
        with tempfile.TemporaryDirectory(prefix="hermes-e2e-") as folder:
            work = Path(folder) / "loja"
            source = f"file://{self.hub.repo.path}"
            subprocess.run(["git", "clone", "-q", source, str(work)], check=True)
            command = [sys.executable, "-m", "hermes.entrypoints.cli", *args]
            done = subprocess.run(command, cwd=work, capture_output=True, text=True, check=False)
        assert done.returncode == 0, done.stderr
        return done.stdout

    def deliver(self, number: int, approver: str | None = None) -> Run:
        """Entra um PR do Hermes (sem CI) e roda o push dele."""
        if approver:
            self.hub.review(number, approver)
        return self.push(self.skip_queue(number))

    def deploy(self, environment: str, state: str, sha: str | None = None) -> int:
        """O CD (Argo CD Notifications, por exemplo) conta que aplicou a ``main`` (ou ``sha``) no
        ``environment``, com o próprio token: cria o Deployment e posta o estado."""
        token = self._token("cd[bot]", {"deployments": "write"}, "ghs_", False)
        ref = sha or self.hub.repo.must("refs/heads/main")
        body = {"ref": ref, "environment": environment, "required_contexts": []}
        code, found = self.api.handle("POST", f"/repos/{REPO}/deployments", token, body)
        assert code == 200, found
        route = f"/repos/{REPO}/deployments/{found['id']}/statuses"
        code, status = self.api.handle("POST", route, token, {"state": state})
        assert code == 200, status
        return int(found["id"])

    # ------------------------------------------------------------------ consultas

    def open(self, prefix: str = "hermes/") -> list[Json]:
        """PRs abertos cuja branch começa com ``prefix``, do mais antigo para o mais novo."""
        pulls: list[Json] = self.hub.state["pulls"]
        return [p for p in pulls if p["state"] == "open" and p["branch"].startswith(prefix)]

    def only(self, prefix: str) -> Json:
        """O único PR aberto com o prefixo."""
        found = self.open(prefix)
        names = [p["branch"] for p in self.open("")]
        assert len(found) == 1, f"esperava um PR {prefix}; abertos: {names}"
        return found[0]

    def number(self, prefix: str) -> int:
        return int(self.only(prefix)["number"])

    def deployed(self, env: str, rev: str = "refs/heads/main") -> dict[str, str]:
        """Digest de cada target no overlay do ambiente."""
        found: dict[str, str] = {}
        for target in example.PATHS:
            path = overlay_path(target, env)
            doc = load_yaml(self.hub.repo.read(rev, path) or "", path) or {}
            for image in doc.get("images", []):
                found[target] = image["digest"]
        return found

    def in_pr(self, number: int, env: str) -> dict[str, str]:
        """Digests que o PR põe no ambiente (só os targets que ele muda)."""
        pr = self.hub.pull(number)
        rev = self.hub.head_sha(pr)
        changed = {p for _, p in self.hub.files(pr)}
        every = self.deployed(env, rev)
        return {t: d for t, d in every.items() if overlay_path(t, env) in changed}

    def live_tokens(self, login: str) -> list[str]:
        """Tokens de ``login`` que ainda valem."""
        return [t for t, found in self.api.tokens.items() if found.login == login]

    def tags(self, target: str) -> set[str]:
        return self.lab.tags(f"acme/{target}")

    def digest(self, target: str, tag: str) -> str | None:
        return self.lab.digest(f"acme/{target}", tag)

    def git_tags(self) -> set[str]:
        return {n.removeprefix("refs/tags/") for n in self.hub.repo.refs("refs/tags")}

    def report(self, run: Run) -> Json:
        """hermes-report.json publicado pela execução."""
        return load((run.artifact("hermes-report") / "hermes-report.json").read_text())

    def rules(self, run: Run) -> set[str]:
        """Regras dos achados bloqueantes do relatório."""
        found = self.report(run)["findings"]
        return {f["rule_id"] for f in found if f["severity"] == "block"}

    def ship(self, title: str, files: Mapping[str, str | None], author: str = "ana") -> str:
        """Código até a homologação: push, PR de dev e PR de homolog."""
        sha = self.commit(title, files, author)
        for env in ("dev", "homolog"):
            run = self.deliver(self.number(f"hermes/promover-{env}-"))
            assert run.ok, run.log()
        return sha

    def to_production(self) -> Run:
        """Candidata aberta até a produção: aceite do caio, aprovação da bia."""
        run = self.deliver(self.number("hermes/candidata-prod-"), "caio")
        assert run.ok, run.log()
        run = self.deliver(self.number("hermes/promover-prod-"), "bia")
        assert run.ok, run.log()
        return run


_QUEUE = "refs/heads/gh-readonly-queue/"


def _ci(run: Run) -> str:
    [call] = load(run.caller)["jobs"].values()
    return str(call["uses"]).partition("@")[0].split("/", 2)[2]


def _listens(caller: str, event: str, ref: str) -> bool:
    """O caller reage ao evento (e, no push, à branch)?"""
    triggers = load(caller)[True] if True in load(caller) else load(caller)["on"]
    if event not in triggers:
        return False
    branches = (triggers[event] or {}).get("branches") if event == "push" else None
    if branches is None:
        return True
    name = ref.removeprefix("refs/heads/")
    patterns = ("^" + re.escape(b).replace(r"\*\*", ".*") + "$" for b in branches)
    return any(re.match(p, name) for p in patterns)


def clone_world(world: World, folder: Path, snapshot: str) -> World:
    """Mundo igual, com o registry de volta ao que era."""
    world.lab.restore(snapshot)
    hub = world.hub.copy_to(folder / "hub")
    return World(world.lab, hub, world.gateway, world.authority, folder / "runs")


def drop(world: World) -> None:
    """Apaga checkouts e repositórios (grandes); ficam logs, eventos, relatórios e o estado."""
    folder = world.runs.parent
    (folder / "estado.json").write_text(json.dumps(world.hub.state, indent=1))
    for path in [*folder.glob("**/work"), folder / "hub"]:
        shutil.rmtree(path, ignore_errors=True)
