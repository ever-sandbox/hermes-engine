"""Avaliação das políticas com o OPA: em contêiner (Dagger, imagem fixada) ou ``opa`` do PATH.

O Hermes não tem nenhuma regra: só entrega o catálogo (``data``) e o estado (``input``) ao OPA
e devolve o valor de ``data.hermes.politicas.relatorio`` como veio.
"""

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from hermes.adapters.containers import ToolError, session

__all__ = ["QUERY", "OpaError", "parse_eval", "run_container", "run_local"]

QUERY = "data.hermes.politicas.relatorio"
_TAIL = 2000


class OpaError(Exception):
    """O OPA não rodou ou não produziu o relatório."""


def _args(regras: str, catalogo: str, estado: str) -> list[str]:
    return ["eval", "--format", "json", "-d", regras, "-d", catalogo, "-i", estado, QUERY]


def parse_eval(stdout: str) -> Any:
    """``result[0].expressions[0].value`` da saída ``--format json`` do ``opa eval``."""
    try:
        return json.loads(stdout)["result"][0]["expressions"][0]["value"]
    except json.JSONDecodeError as exc:
        msg = f"saída do opa não é JSON: {stdout[-_TAIL:]}"
        raise OpaError(msg) from exc
    except (KeyError, IndexError, TypeError) as exc:
        msg = f"{QUERY} indefinido: confira se --regras aponta para o diretório policy/ das regras"
        raise OpaError(msg) from exc


def run_local(regras: Path, catalogo: Path, estado: Path) -> Any:
    """Roda o ``opa`` do PATH (offline, testes)."""
    binary = shutil.which("opa")
    if binary is None:
        msg = "opa não encontrado no PATH (instale o OPA 1.x ou use --opa container)"
        raise OpaError(msg)
    command = [binary, *_args(str(regras), str(catalogo), str(estado))]
    try:
        done = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        msg = f"falha ao rodar o opa: {exc}"
        raise OpaError(msg) from exc
    if done.returncode != 0:
        msg = f"opa eval falhou ({done.returncode}): {(done.stdout + done.stderr)[-_TAIL:]}"
        raise OpaError(msg)
    return parse_eval(done.stdout)


async def _in_container(regras: Path, catalogo: Path, estado: Path) -> str:
    async with session(estado.parent) as runner:
        args = _args("/politicas", "/catalogo.yml", "/estado.json")
        return await runner.opa_eval(regras, catalogo, estado, args)


def run_container(regras: Path, catalogo: Path, estado: Path) -> Any:
    """Roda o OPA da imagem fixada por digest, via Dagger."""
    try:
        stdout = asyncio.run(_in_container(regras.resolve(), catalogo.resolve(), estado.resolve()))
    except ToolError as exc:
        msg = f"opa eval falhou no contêiner: {exc}"
        raise OpaError(msg) from exc
    return parse_eval(stdout)
