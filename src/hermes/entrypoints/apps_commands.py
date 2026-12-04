"""``hermes apps``: cria, registra e confere os GitHub Apps do Hermes numa org."""

import argparse
import re
import sys
import webbrowser
from pathlib import Path
from typing import Any

from hermes.adapters.app_setup import (
    AppKey,
    AppStore,
    AppTimeoutError,
    app_client,
    convert,
    wait_for_code,
)
from hermes.adapters.yaml_loader import parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.domain.findings import ExitCode
from hermes.domain.github_apps import (
    APPS,
    DEFAULT_PREFIX,
    AppSpec,
    app_specs,
    manifest,
    name_problem,
)
from hermes.services.apps import (
    AppSource,
    KeyLostError,
    check_app,
    create_app,
    lost_key_help,
    register_app,
)

__all__ = ["register"]

_ORG = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?")


def _names(pairs: list[str]) -> dict[str, str]:
    found = dict(p.split("=", 1) for p in pairs if "=" in p)
    unknown = sorted(set(found) - {a.key for a in APPS})
    if unknown or len(found) != len(pairs):
        msg = f"--nome usa APP=NOME, com APP em {', '.join(a.key for a in APPS)}"
        raise ValueError(msg)
    return found


def _specs(args: argparse.Namespace) -> list[AppSpec]:
    if not _ORG.fullmatch(args.org_name):
        msg = f"org inválida: {args.org_name!r}"
        raise ValueError(msg)
    text = args.config.read_text(encoding="utf-8")
    config = parse_contract(text, str(args.config), HermesOrgConfig)
    delivery = args.repos_entrega.split(",") if args.repos_entrega else None
    specs = app_specs(
        config.governanca.repositorios,
        config.engine.repo,
        getattr(args, "prefixo", DEFAULT_PREFIX),
        _names(getattr(args, "nome", [])),
        delivery,
    )
    problems = [p for s in specs if (p := name_problem(s.name))]
    if problems:
        raise ValueError("; ".join(problems))
    return [s for s in specs if args.app in (None, s.key)]


def _store(args: argparse.Namespace) -> AppStore:
    return AppStore(args.chaves.expanduser() / args.org_name)


def _open(url: str) -> None:
    sys.stdout.write(f"  abra no navegador: {url}\n")
    sys.stdout.flush()
    webbrowser.open(url)


def _create(args: argparse.Namespace) -> int:
    home = f"https://github.com/{args.org_name}"

    def ask(spec: AppSpec) -> str:
        sys.stdout.write(f"{spec.key}: criando {spec.name!r}\n")
        return wait_for_code(args.org_name, lambda back: manifest(spec, home, back), _open)

    for spec in _specs(args):
        try:
            lines, install = create_app(_store(args), spec, args.org_name, AppSource(ask, convert))
        except KeyLostError as error:
            sys.stderr.write(f"✗ {error}\n")
            return ExitCode.CONFIG_ERROR
        except (AppTimeoutError, KeyboardInterrupt) as error:
            why = str(error) or "interrompido"
            sys.stderr.write(f"✗ {why}: {lost_key_help(spec, args.org_name)}\n")
            return ExitCode.CONFIG_ERROR
        sys.stdout.write("".join(f"{line}\n" for line in lines))
        if install:
            _open(install)
    return ExitCode.PASS


def _register(args: argparse.Namespace) -> int:
    if (args.id is None) != (args.pem is None):
        msg = "informe --id e --pem juntos (ou nenhum, para só atualizar o nome)"
        raise ValueError(msg)
    key = AppKey(args.id, args.pem.expanduser()) if args.id is not None else None
    (spec,) = _specs(args)
    lines = register_app(_store(args), spec, args.org_name, key, app_client)
    sys.stdout.write("".join(f"{line}\n" for line in lines))
    if args.pem is not None:
        sys.stdout.write(f"  apague o original: {args.pem}\n")
    return ExitCode.PASS


def _check(args: argparse.Namespace) -> int:
    problems = [
        p for s in _specs(args) for p in check_app(_store(args), s, args.org_name, app_client)
    ]
    if problems:
        sys.stderr.write("".join(f"✗ {p}\n" for p in problems))
        return ExitCode.CHECK_FAILED
    sys.stdout.write("✓ permissões e repositórios dos Apps conferem\n")
    return ExitCode.PASS


def register(sub: Any) -> None:
    """Adiciona ``hermes apps criar|conferir|registrar``."""
    actions = sub.add_parser("apps", help="GitHub Apps do Hermes").add_subparsers(
        dest="acao", required=True
    )
    for name, handler, text in (
        ("criar", _create, "cria os Apps pelo navegador"),
        ("conferir", _check, "compara permissões e repositórios com o esperado"),
        ("registrar", _register, "registra um App que já existe (ou o nome novo dele)"),
    ):
        cmd = actions.add_parser(name, help=text)
        cmd.set_defaults(handler=handler)
        cmd.add_argument("org_name")
        cmd.add_argument("--config", type=Path, required=True, help="hermes-org.yml local")
        cmd.add_argument(
            "--app", choices=[a.key for a in APPS], help="só um App", required=name == "registrar"
        )
        cmd.add_argument("--repos-entrega", help="repos do App de Entrega, por vírgula")
        cmd.add_argument(
            "--chaves", type=Path, default=Path("~/.hermes-apps"), help="pasta das chaves"
        )
    known = actions.choices["registrar"]
    known.add_argument("--id", type=int, help="App ID (página do App no GitHub)")
    known.add_argument("--pem", type=Path, help="chave privada baixada do GitHub")
    create = actions.choices["criar"]
    create.add_argument("--prefixo", default=DEFAULT_PREFIX, help="prefixo dos nomes")
    create.add_argument(
        "--nome", action="append", default=[], metavar="APP=NOME", help="nome de um App"
    )
