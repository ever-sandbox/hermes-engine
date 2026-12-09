"""Execução dos workflows do engine: um mini GitHub Actions.

Lê o caller do repositório de exemplo e o ``.github/workflows/*.yml`` do engine, e roda cada job
com o ``env``, as condições, as permissões e os artefatos que o YAML declara. Nada do fluxo está
escrito aqui: se um job do ``ci.yml`` deixar de passar o SHA-256 do relatório, o E2E quebra.

Trocas: ``uvx --from git+...`` vira o engine desta árvore; checkout, artefatos e o token de App
são imitados; os jobs rodam em sequência.
"""

import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

from hermes import __version__
from tests.e2e.lab.expressions import Scope
from tests.e2e.lab.hub import REPO, Json

ROOT = Path(__file__).resolve().parents[3]
ENGINE = "acme/hermes-engine"
_COMMAND_TIMEOUT = 600


def load(text: str) -> Json:
    found: Json = YAML(typ="safe").load(text)
    return found


@dataclass
class Job:
    """Resultado de um job."""

    result: str
    outputs: dict[str, str] = field(default_factory=dict)
    log: str = ""


@dataclass
class Run:
    """Uma execução: o evento, o commit e os jobs (guardados para reexecutar)."""

    id: int
    event: str
    payload: Json
    sha: str
    ref: str
    actor: str
    folder: Path
    caller: str
    """Arquivo do caller no repositório."""
    inputs: dict[str, str] = field(default_factory=dict)
    attempt: int = 0
    jobs: dict[str, Job] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return all(j.result in ("success", "skipped") for j in self.jobs.values())

    @property
    def results(self) -> dict[str, str]:
        return {n: j.result for n, j in self.jobs.items()}

    def log(self, *names: str) -> str:
        """Saída dos jobs (todos, se nenhum for pedido)."""
        chosen = names or tuple(self.jobs)
        return "\n".join(f"== {n} ({self.jobs[n].result})\n{self.jobs[n].log}" for n in chosen)

    def artifact(self, name: str) -> Path:
        return self.folder / "artifacts" / name


@dataclass(frozen=True)
class Kill:
    """Mata (SIGKILL) o processo do job quando a condição acontecer: a máquina que some."""

    job: str
    when: Callable[[], bool]


class JobDiedError(Exception):
    """O job acabou no meio: nenhum passo seguinte roda."""


@dataclass
class Platform:
    """O que o Actions tem fora do YAML: variáveis, segredos e quem emite tokens."""

    variables: dict[str, str]
    secrets: dict[str, str]
    base_env: dict[str, str]
    checkout: Callable[[Path, Run, bool], None]
    job_token: Callable[[Run, Mapping[str, str]], str]
    app_token: Callable[[Mapping[str, str]], str | None]
    signing_token: Callable[[Run, str], str]
    """(execução, ref do workflow) -> token OIDC do job com ``id-token: write``."""
    revoke: Callable[[str], None]
    """Fim do job: a action revoga o token de App que emitiu (sem ``skip-token-revoke``)."""


@dataclass
class Runner:
    """Executa um :class:`Run`."""

    platform: Platform
    run: Run
    kill: Kill | None = None
    _killed: bool = False
    _issued: list[str] = field(default_factory=list)
    _graph: dict[str, list[str]] = field(default_factory=dict)

    def execute(self, only: set[str] | None = None) -> Run:
        """Roda os jobs; com ``only``, os demais ficam como estavam."""
        run = self.run
        run.attempt += 1
        (run.folder / "artifacts").mkdir(parents=True, exist_ok=True)
        (run.folder / "event.json").write_text(json.dumps(run.payload))
        caller = load(run.caller)
        [call] = caller["jobs"].values()
        path, _, ref = str(call["uses"]).partition("@")
        workflow = load((ROOT / path.removeprefix(f"{ENGINE}/")).read_text())
        outer = Scope(self._context())
        outer.context["secrets"] = self.platform.secrets
        inputs = {k: outer.fill(v) for k, v in call.get("with", {}).items()}
        secrets = {k: outer.fill(v) for k, v in call.get("secrets", {}).items()}
        self._graph = {n: list(j.get("needs", [])) for n, j in workflow["jobs"].items()}
        for name, job in workflow["jobs"].items():
            if only is not None and name not in only:
                continue
            run.jobs[name] = self._job(
                name, job, self._job_context(ref, path, inputs, secrets), caller["permissions"]
            )
        return run

    def _context(self) -> dict[str, Any]:
        run = self.run
        event = {**run.payload, "inputs": run.inputs}
        return {
            "github": {
                "event_name": run.event,
                "event": event,
                "ref": run.ref,
                "repository_owner": REPO.split("/")[0],
            },
            "inputs": run.inputs,
            "vars": self.platform.variables,
            "steps": {},
            "needs": {},
            "env": {},
        }

    def _job_context(
        self, ref: str, path: str, inputs: dict[str, str], secrets: dict[str, str]
    ) -> Scope:
        context = self._context()
        context["inputs"] = inputs
        context["secrets"] = secrets
        context["job"] = {
            "workflow_repository": ENGINE,
            "workflow_sha": "e" * 40,
            "workflow_ref": f"{path}@refs/tags/{ref}",
        }
        return Scope(context)

    def _job(self, name: str, job: Json, scope: Scope, granted: Json) -> Job:
        needs = job.get("needs", [])
        done = {n: self.run.jobs[n] for n in needs}
        scope.context["needs"] = {
            n: {"result": j.result, "outputs": j.outputs} for n, j in done.items()
        }
        # success() do job olha TODOS os ancestrais, como no Actions: um gate pulado lá atrás
        # pula quem depende dele sem função de estado (pulado não é sucesso).
        scope.failed = any(self.run.jobs[n].result != "success" for n in self._ancestors(name))
        if not scope.condition(job.get("if")):
            return Job("skipped")
        scope.failed = False
        permissions = _capped(job.get("permissions", {}), granted)
        token = self.platform.job_token(self.run, permissions)
        scope.context["github"]["token"] = token
        scope.context["env"] = {k: scope.fill(v) for k, v in job.get("env", {}).items()}
        folder = self.run.folder / f"{name}-{self.run.attempt}"
        folder.mkdir()
        log: list[str] = []
        try:
            self._steps(job, scope, folder, permissions, log)
        except JobDiedError:
            return Job("failure", {}, "\n".join(log) + "\n[job morto]")
        finally:
            while self._issued:
                self.platform.revoke(self._issued.pop())
        outputs = {k: scope.fill(v) for k, v in job.get("outputs", {}).items()}
        return Job("failure" if scope.failed else "success", outputs, "\n".join(log))

    def _ancestors(self, name: str) -> set[str]:
        found: set[str] = set()
        pending = list(self._graph.get(name, []))
        while pending:
            parent = pending.pop()
            if parent not in found:
                found.add(parent)
                pending += self._graph.get(parent, [])
        return {n for n in found if n in self.run.jobs}

    def _steps(
        self, job: Json, scope: Scope, folder: Path, permissions: dict[str, str], log: list[str]
    ) -> None:
        work = folder / "work"
        work.mkdir()  # o passo antes do checkout roda na pasta vazia
        for step in job["steps"]:
            found = {"outcome": "skipped", "conclusion": "skipped", "outputs": {}}
            if "id" in step:
                scope.context["steps"][step["id"]] = found
            if not scope.condition(step.get("if")):
                continue
            if "uses" in step:
                ok, outputs = self._action(step, scope, work)
            else:
                ok, outputs = self._command(step, scope, (folder, work), permissions, log)
            found["outputs"] = outputs
            found["outcome"] = "success" if ok else "failure"
            if not ok and not step.get("continue-on-error"):
                scope.failed = True

    # ------------------------------------------------------------------ actions

    def _action(self, step: Json, scope: Scope, work: Path) -> tuple[bool, dict[str, str]]:
        name = str(step["uses"]).split("@")[0]
        given = {k: scope.fill(v) for k, v in step.get("with", {}).items()}
        if name == "actions/checkout" and given.get("repository"):
            return True, {}  # o engine: aqui é esta árvore (ver _command)
        if name == "actions/checkout":
            self.platform.checkout(work, self.run, given.get("fetch-depth") == "0")
            return True, {}
        if name == "actions/upload-artifact":
            return self._upload(given, work), {}
        if name == "actions/download-artifact":
            return self._download(given, work), {}
        if name == "actions/create-github-app-token":
            token = self.platform.app_token(given)
            if token and given.get("skip-token-revoke") != "true":
                self._issued.append(token)
            return token is not None, {"token": token or ""}
        if name == "astral-sh/setup-uv":
            return True, {}
        msg = f"action não imitada: {name}"
        raise NotImplementedError(msg)

    def _upload(self, given: dict[str, str], work: Path) -> bool:
        source, target = work / given["path"], self.run.artifact(given["name"])
        if not source.is_file():
            return given.get("if-no-files-found") != "error"
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy(source, target / source.name)
        return True

    def _download(self, given: dict[str, str], work: Path) -> bool:
        if "pattern" in given:  # merge-multiple: todos os artefatos do padrão na mesma pasta
            found = sorted(self.run.folder.glob(f"artifacts/{given['pattern']}"))
            for folder in found:
                for path in folder.iterdir():
                    shutil.copy(path, work / path.name)
            return bool(found)
        source = self.run.artifact(given["name"])
        if not source.is_dir():
            return False
        for path in source.iterdir():
            shutil.copy(path, work / path.name)
        return True

    # ------------------------------------------------------------------ run:

    def _command(
        self,
        step: Json,
        scope: Scope,
        folders: tuple[Path, Path],
        permissions: dict[str, str],
        log: list[str],
    ) -> tuple[bool, dict[str, str]]:
        folder, work = folders
        env = self._env(folder, permissions, scope)
        env |= scope.context["env"]
        env |= {k: scope.fill(v) for k, v in step.get("env", {}).items()}
        words = [_expand(w, env) for w in shlex.split(step["run"])]
        assert words[:2] == ["uvx", "--from"] and words[3] == "hermes", words
        command = [sys.executable, "-m", "hermes.entrypoints.cli", *words[4:]]
        output = folder / "output"
        output.touch()
        code = self._spawn(command, work, env, folder, log)
        pairs = (line.partition("=") for line in output.read_text().splitlines() if line)
        log.append(f"$ hermes {shlex.join(words[4:])} -> {code}")
        return code == 0, {k: v for k, _, v in pairs}

    def _spawn(
        self, command: list[str], work: Path, env: dict[str, str], folder: Path, log: list[str]
    ) -> int:
        started = time.monotonic()
        with (folder / "log.txt").open("ab") as sink:
            child = subprocess.Popen(
                command, cwd=work, env=env, stdout=sink, stderr=sink, start_new_session=True
            )
            killer = self._watch(child, folder.name.rpartition("-")[0])
            try:
                code = child.wait(_COMMAND_TIMEOUT)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                code = child.wait()
                log.append(f"[tempo esgotado: {_COMMAND_TIMEOUT}s]")
            if killer is not None:
                killer.join()
        log.append((folder / "log.txt").read_text(errors="replace"))
        log.append(f"[{time.monotonic() - started:.1f}s]")
        if self._killed:
            self._killed, self.kill = False, None
            raise JobDiedError
        return code

    def _watch(self, child: "subprocess.Popen[bytes]", job: str) -> threading.Thread | None:
        kill = self.kill
        if kill is None or kill.job != job:
            return None

        def watch() -> None:
            while child.poll() is None:
                if kill.when():
                    self._killed = True
                    os.killpg(child.pid, signal.SIGKILL)
                    return
                time.sleep(0.02)

        thread = threading.Thread(target=watch, daemon=True)
        thread.start()
        return thread

    def _env(self, folder: Path, permissions: dict[str, str], scope: Scope) -> dict[str, str]:
        run = self.run
        env = {
            **self.platform.base_env,
            "CI": "true",
            "GITHUB_ACTIONS": "true",
            "GITHUB_EVENT_NAME": run.event,
            "GITHUB_EVENT_PATH": str(run.folder / "event.json"),
            "GITHUB_SHA": run.sha,
            "GITHUB_REF": run.ref,
            "GITHUB_REF_NAME": _ref_name(run.ref),
            "GITHUB_REPOSITORY": REPO,
            "GITHUB_ACTOR": run.actor,
            "GITHUB_TRIGGERING_ACTOR": run.actor,
            "GITHUB_RUN_ID": str(run.id),
            "GITHUB_RUN_NUMBER": str(run.id),
            "GITHUB_RUN_ATTEMPT": str(run.attempt),
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_OUTPUT": str(folder / "output"),
            "GITHUB_STEP_SUMMARY": str(folder / "summary.md"),
            "RUNNER_TEMP": str(folder),
        }
        if permissions.get("id-token") == "write":
            ref = scope.context["job"]["workflow_ref"]
            env["ACTIONS_ID_TOKEN_REQUEST_URL"] = "https://oidc.acme.example/token"  # noqa: S105
            env["ACTIONS_ID_TOKEN_REQUEST_TOKEN"] = self.platform.signing_token(run, ref)
        return env


def _capped(wanted: Mapping[str, str], granted: Mapping[str, str]) -> dict[str, str]:
    """O workflow chamado nunca tem mais do que o caller deu."""
    rank = {"none": 0, "read": 1, "write": 2}
    names = {0: "none", 1: "read", 2: "write"}
    levels = {k: min(rank[v], rank[granted.get(k, "none")]) for k, v in wanted.items()}
    over = {k: v for k, v in wanted.items() if rank[v] > levels[k]}
    assert not over, f"o caller não concede {over}"
    return {k: names[v] for k, v in levels.items()}


def _expand(word: str, env: Mapping[str, str]) -> str:
    for name in sorted(env, key=len, reverse=True):
        word = word.replace(f"${name}", env[name])
    assert "$" not in word, word
    return word


def _ref_name(ref: str) -> str:
    for prefix in ("refs/heads/", "refs/tags/", "refs/pull/"):
        ref = ref.removeprefix(prefix)
    return ref


def engine_ref() -> str:
    """Versão do engine desta árvore."""
    return f"hermes/v{__version__}"
