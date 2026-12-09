"""``hermes novo-pedido``: o pedido de repositório por issue no ``.github`` (ADR 0038, §3).

Roda no workflow reutilizável ``novo-repo.yml``, a partir do evento do Actions
(``GITHUB_EVENT_PATH``):

    hermes novo-pedido validar   # issue aberta ou editada: plano ou erro na issue
    hermes novo-pedido decidir   # comentário /aprovar ou /recusar <motivo> de um admin
    hermes novo-pedido extrair --saida novo.json   # o pedido aprovado, para o hermes novo --apply
    hermes novo-pedido concluir --resultado success|failure

Quem pediu é sempre o autor da issue: o ``pedido_por`` do corpo é sobrescrito. As etiquetas e
os comentários usam o ``GITHUB_TOKEN`` do ``.github``; os times de ``administradores`` são lidos
com o token da App Hermes Leitura (``HERMES_TOKEN_LEITURA``), quando houver.
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

from pydantic import ValidationError

from hermes import __version__
from hermes.adapters.github import GitHubClient, GitHubError, client_from_env
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import write_output
from hermes.adapters.yaml_loader import parse_contract
from hermes.contracts.new_repo import NewRepoSpec
from hermes.contracts.org_config import HermesOrgConfig
from hermes.domain.findings import ExitCode
from hermes.domain.new_repo_request import (
    APPROVED,
    CREATING,
    INVALID,
    LABEL,
    READY,
    REFUSED,
    Command,
    RequestError,
    admin_teams,
    is_admin_login,
    is_request,
    labels_of,
    parse_command,
    request_data,
)
from hermes.services.new_repo import build_tree
from hermes.services.new_repo_context import NewRepoContext
from hermes.services.new_repo_text import PLAN_MARKER, plan_markdown

__all__ = ["register"]

_DECIDED = (CREATING, READY, REFUSED)


class _Issue:
    """A issue do evento e as escritas nela (etiquetas, comentários, estado)."""

    def __init__(self, gh: GitHubClient, repo: str, issue: dict[str, Any]) -> None:
        self.gh, self.repo, self.data = gh, repo, issue
        self.number = int(issue["number"])
        self.path = f"/repos/{repo}/issues/{self.number}"

    @property
    def author(self) -> str:
        return str((self.data.get("user") or {}).get("login", ""))

    @property
    def labels(self) -> set[str]:
        return labels_of(self.data)

    def add(self, *labels: str) -> None:
        missing = [label for label in labels if label not in self.labels]
        if missing:
            self.gh.call("POST", f"{self.path}/labels", {"labels": missing})

    def remove(self, *labels: str) -> None:
        for label in (label for label in labels if label in self.labels):
            try:
                self.gh.call("DELETE", f"{self.path}/labels/{quote(label, safe='')}")
            except GitHubError as error:
                if error.status != 404:
                    raise

    def comment(self, body: str) -> None:
        self.gh.call("POST", f"{self.path}/comments", {"body": body})

    def upsert(self, marker: str, body: str) -> None:
        PullRequests(self.gh, self.repo).upsert_comment(self.number, marker, body)

    def close(self, reason: str) -> None:
        self.gh.call("PATCH", self.path, {"state": "closed", "state_reason": reason})


def _event() -> dict[str, Any]:
    path = os.environ.get("GITHUB_EVENT_PATH")
    if not path:
        msg = "GITHUB_EVENT_PATH não definido: este comando roda no workflow novo-repo.yml"
        raise ValueError(msg)
    return dict(json.loads(Path(path).read_text(encoding="utf-8")))


def _issue(event: dict[str, Any]) -> _Issue:
    repo = os.environ.get("GITHUB_REPOSITORY") or str(event["repository"]["full_name"])
    return _Issue(
        client_from_env({"GITHUB_TOKEN": os.environ.get("GITHUB_TOKEN", "")}), repo, event["issue"]
    )


def _org(issue: _Issue) -> str:
    return issue.repo.split("/", 1)[0]


def _config(args: argparse.Namespace) -> HermesOrgConfig:
    return parse_contract(
        args.config.read_text(encoding="utf-8"), str(args.config), HermesOrgConfig
    )


def _spec(issue: _Issue) -> NewRepoSpec:
    """O pedido da issue, validado; ``ValueError`` com a explicação se não valer."""
    data = request_data(issue.data.get("body"), issue.author)
    try:
        return NewRepoSpec.model_validate(data)
    except ValidationError as exc:
        problems = "\n".join(
            f"- `{'.'.join(str(p) for p in err['loc']) or '(raiz)'}`: {err['msg']}"
            for err in exc.errors()
        )
        msg = f"o pedido não segue o contrato `hermes-novo.schema.json`:\n\n{problems}"
        raise RequestError(msg) from exc


def _context(config: HermesOrgConfig, org: str) -> NewRepoContext:
    return NewRepoContext(
        org=org,
        engine_repo=config.engine.repo,
        engine_version=__version__,
        registry=config.registry,
        docs_url=config.identidade.documentacao or "",
        liquibase_base=config.banco.imagem_base or "",
    )


def _invalid_body(error: Exception) -> str:
    return (
        f"{PLAN_MARKER}\n"
        "## ❌ Pedido inválido\n\n"
        f"{error}\n\n"
        "Corrija o bloco ```json do corpo da issue (ou abra o pedido de novo pelo portal). O "
        "Hermes confere outra vez a cada edição.\n"
    )


def _run_link() -> str:
    run_id = os.environ.get("GITHUB_RUN_ID")
    if not run_id:
        return ""
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    return (
        f" ([execução]({server}/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{run_id}))"
    )


def _validar(args: argparse.Namespace) -> int:
    event = _event()
    issue = _issue(event)
    if not is_request(issue.data):
        sys.stdout.write("não é um pedido de repositório: nada a fazer\n")
        return ExitCode.PASS
    decided = sorted(issue.labels & set(_DECIDED))
    if decided or issue.data.get("state") == "closed":
        sys.stdout.write(f"pedido já decidido ({', '.join(decided) or 'fechado'}): nada a fazer\n")
        return ExitCode.PASS
    issue.add(LABEL)
    try:
        spec = _spec(issue)
        tree = build_tree(spec, _context(_config(args), _org(issue)))
    except ValueError as error:
        issue.upsert(PLAN_MARKER, _invalid_body(error))
        issue.remove(APPROVED)
        issue.add(INVALID)
        sys.stdout.write(f"✗ pedido inválido: {error}\n")
        return ExitCode.PASS
    issue.upsert(PLAN_MARKER, plan_markdown(spec, _org(issue), tree))
    issue.remove(INVALID)
    sys.stdout.write(f"✓ plano de {_org(issue)}/{spec.nome} publicado na issue #{issue.number}\n")
    return ExitCode.PASS


def _is_admin(config: HermesOrgConfig, login: str) -> bool:
    entries = config.administradores
    if is_admin_login(entries, login):
        return True
    teams = admin_teams(entries)
    token = os.environ.get("HERMES_TOKEN_LEITURA")
    if not teams:
        return False
    if not token:
        sys.stderr.write(
            "⚠ administradores tem times, mas a App Hermes Leitura não está configurada: só os "
            "logins da lista valem\n"
        )
        return False
    reader = client_from_env({"GITHUB_TOKEN": token})
    for org, team in teams:
        found = reader.get(f"/orgs/{org}/teams/{team}/memberships/{login}")
        if isinstance(found, dict) and found.get("state") == "active":
            return True
    return False


def _admins_text(config: HermesOrgConfig) -> str:
    names = [f"`{e}`" if "*" in e else f"@{e}" for e in config.administradores]
    return ", ".join(names) or "(nenhum: preencha `administradores` no `hermes-org.yml`)"


def _refuse(issue: _Issue, who: str, command: Command) -> int:
    if not command.reason:
        issue.comment(f"@{who}, diga o motivo na mesma linha: `/recusar <motivo>`.")
        return ExitCode.PASS
    issue.comment(f"## Pedido recusado\n\nRecusado por @{who}: {command.reason}")
    issue.remove(APPROVED, INVALID)
    issue.add(REFUSED)
    issue.close("not_planned")
    sys.stdout.write(f"pedido #{issue.number} recusado por {who}\n")
    return ExitCode.PASS


def _approve(issue: _Issue, who: str, args: argparse.Namespace) -> int:
    if who.casefold() == issue.author.casefold():
        issue.comment(
            f"@{who}, quem pede não aprova o próprio pedido (quatro olhos). Peça a outro admin "
            "da plataforma."
        )
        return ExitCode.PASS
    try:
        spec = _spec(issue)
        build_tree(spec, _context(_config(args), _org(issue)))
    except ValueError as error:
        issue.comment(f"@{who}, o pedido está inválido e não pode ser aprovado:\n\n{error}")
        issue.add(INVALID)
        return ExitCode.PASS
    issue.add(APPROVED, CREATING)
    issue.comment(
        f"Aprovado por @{who}. O Hermes está criando `{_org(issue)}/{spec.nome}`{_run_link()}."
    )
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        write_output(Path(target), "criar=true\n", append=True)
    sys.stdout.write(f"✓ pedido #{issue.number} aprovado por {who}: criar {spec.nome}\n")
    return ExitCode.PASS


def _decidir(args: argparse.Namespace) -> int:
    event = _event()
    issue = _issue(event)
    comment = event.get("comment") or {}
    command = parse_command(comment.get("body"))
    user = comment.get("user") or {}
    if command is None or not is_request(issue.data) or user.get("type") == "Bot":
        sys.stdout.write("comentário sem comando do pedido: nada a fazer\n")
        return ExitCode.PASS
    who = str(user.get("login", ""))
    decided = sorted(issue.labels & set(_DECIDED))
    if decided or issue.data.get("state") == "closed":
        state = ", ".join(decided) or "fechado"
        issue.comment(f"@{who}, este pedido já foi decidido ({state}).")
        return ExitCode.PASS
    config = _config(args)
    if not _is_admin(config, who):
        issue.comment(
            f"Obrigado, @{who}! Só um admin da plataforma (`administradores` do "
            f"`hermes-org.yml`) aprova ou recusa pedidos de repositório: {_admins_text(config)}."
        )
        return ExitCode.PASS
    if command.name == "recusar":
        return _refuse(issue, who, command)
    return _approve(issue, who, args)


def _extrair(args: argparse.Namespace) -> int:
    issue = _issue(_event())
    spec = _spec(issue)
    write_output(args.saida, spec.model_dump_json(indent=2))
    sys.stdout.write(f"pedido de {spec.nome} (por {spec.pedido_por}) gravado em {args.saida}\n")
    return ExitCode.PASS


def _concluir(args: argparse.Namespace) -> int:
    issue = _issue(_event())
    if args.resultado == "success":
        issue.remove(CREATING)
        issue.add(READY)
        issue.close("completed")
        sys.stdout.write(f"✓ pedido #{issue.number} pronto\n")
        return ExitCode.PASS
    issue.remove(CREATING, APPROVED)
    issue.comment(
        f"## ❌ A criação falhou{_run_link()}\n\n"
        "Veja o log da execução. Corrigida a causa, um admin comenta `/aprovar` de novo: o Hermes "
        "continua de onde parou e não sobrescreve nada."
    )
    sys.stdout.write(f"✗ pedido #{issue.number}: criação falhou\n")
    return ExitCode.PASS


def register(sub: Any) -> None:
    """Adiciona ``hermes novo-pedido``."""
    cmd = sub.add_parser(
        "novo-pedido", help="pedido de repositório por issue (workflow novo-repo.yml)"
    )
    steps = cmd.add_subparsers(dest="passo", required=True)
    config = argparse.ArgumentParser(add_help=False)
    config.add_argument(
        "--config", type=Path, default=Path("hermes-org.yml"), help="hermes-org.yml da org"
    )
    steps.add_parser(
        "validar", parents=[config], help="confere o pedido e publica o plano na issue"
    ).set_defaults(handler=_validar)
    steps.add_parser(
        "decidir", parents=[config], help="trata /aprovar e /recusar <motivo> de um admin"
    ).set_defaults(handler=_decidir)
    extrair = steps.add_parser("extrair", help="grava o pedido da issue (para o --apply)")
    extrair.add_argument("--saida", type=Path, required=True, help="arquivo JSON do pedido")
    extrair.set_defaults(handler=_extrair)
    concluir = steps.add_parser("concluir", help="etiquetas e comentário depois do --apply")
    concluir.add_argument("--resultado", required=True, help="outcome do passo do --apply")
    concluir.set_defaults(handler=_concluir)
