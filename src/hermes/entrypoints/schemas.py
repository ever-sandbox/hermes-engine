"""``hermes-schemas``: gera, confere e valida os contratos publicados.

Uso:
    hermes-schemas export [DIR]          grava os JSON Schemas (padrão: schemas/)
    hermes-schemas check [DIR]           falha se algum schema estiver desatualizado
    hermes-schemas validate ARQ CONTRATO valida um YAML/JSON (contrato: repo|org|waivers|novo)
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from hermes.adapters.schema_files import check_schemas, export_schemas, validate_file

__all__ = ["main"]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hermes-schemas")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("export", "check"):
        cmd = sub.add_parser(name)
        cmd.add_argument("directory", nargs="?", default="schemas", type=Path)
    validate = sub.add_parser("validate")
    validate.add_argument("file", type=Path)
    validate.add_argument("contract", choices=["repo", "org", "waivers", "novo"])
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Executa o comando e devolve o código de saída do Hermes."""
    args = _parser().parse_args(argv)
    if args.command == "export":
        return export_schemas(args.directory, sys.stdout)
    if args.command == "check":
        return check_schemas(args.directory, sys.stdout)
    return validate_file(args.file, args.contract, sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
