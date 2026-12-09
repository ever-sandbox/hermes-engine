"""CLI do Dagger já instalado no runner, para o SDK não baixá-lo a cada job.

O SDK Python ignora o ``dagger`` do PATH e baixa o CLI de dl.dagger.io; só respeita a
variável ``_EXPERIMENTAL_DAGGER_CLI_BIN``. Um download lento já derrubou um job da fila.
"""

import os
import re
import shutil
import subprocess
from collections.abc import MutableMapping

__all__ = ["CLI_ENV", "use_local_cli"]

CLI_ENV = "_EXPERIMENTAL_DAGGER_CLI_BIN"
_VERSION_RE = re.compile(r"\bv?(\d+\.\d+\.\d+)\b")


def _cli_version(cli: str) -> str | None:
    try:
        out = subprocess.run(
            [cli, "version"], capture_output=True, text=True, timeout=15, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    match = _VERSION_RE.search(out)
    return match.group(1) if match else None


def use_local_cli(version: str, environ: MutableMapping[str, str] | None = None) -> str | None:
    """Aponta o SDK para o ``dagger`` do PATH se ele tiver exatamente ``version``.

    Quem já definiu a variável manda. Sem ``dagger`` no PATH, ou com outra versão,
    nada muda e o SDK baixa o CLI como antes. Devolve o caminho usado, se houver.
    """
    env = os.environ if environ is None else environ
    if env.get(CLI_ENV):
        return env[CLI_ENV]
    cli = shutil.which("dagger", path=env.get("PATH"))
    if cli is None or _cli_version(cli) != version:
        return None
    env[CLI_ENV] = cli
    return cli
