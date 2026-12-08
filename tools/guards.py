"""Guards de engenharia do self-CI. Configuração em ``[tool.hermes-guards]`` do pyproject.

    python -m tools.guards size        arquivos .py acima do limite de linhas
    python -m tools.guards literals    termos proibidos (org, empresa) em qualquer arquivo
    python -m tools.guards workflows   lógica em ``run:`` e actions sem SHA fixo nos workflows
    python -m tools.guards changelog   versão do pyproject sem seção no ``CHANGELOG.md``

Os termos proibidos nunca ficam no repo: vêm de ``HERMES_FORBIDDEN_LITERALS`` (separados por
vírgula ou quebra de linha) e/ou do arquivo local não versionado ``.hermes-forbidden``.
"""

import argparse
import os
import re
import sys
import tomllib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

from tools.changelog import CHANGELOG, check_changelog

__all__ = ["Violation", "check_literals", "check_sizes", "check_workflows", "main"]

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN_FILE = ".hermes-forbidden"
_SHELL_LOGIC = re.compile(r"&&|\|\||[|;`]|\$\(|\b(if|then|for|while|case|do)\b")
# Nenhuma expressão entra no shell: input, variable, evento e até ``engine-ref`` podem trazer
# texto que o shell executa. Tudo passa por ``env:`` e é lido como "$NOME".
_EXPR = re.compile(r"\$\{\{")
# Action de terceiro só por SHA completo de commit, com a versão legível ao lado:
# ``uses: dono/action@<40 hex> # vX.Y.Z``. Tag e branch podem ser movidas por quem publica.
_USES = re.compile(r"^\s*(?:-\s+)?uses:\s*(\S+)(.*)$")
_PINNED = re.compile(r"@[0-9a-f]{40}$")
_VERSION_NOTE = re.compile(r"^\s*#\s*v\d+\.\d+\.\d+\s*$")


@dataclass(frozen=True)
class Violation:
    """Uma violação: onde, o quê e se bloqueia."""

    location: str
    message: str
    blocking: bool = True


def _config(root: Path) -> Mapping[str, Any]:
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    config: Mapping[str, Any] = data["tool"]["hermes-guards"]
    return config


def _files(root: Path, paths: Sequence[str], exclude: Sequence[str]) -> Iterator[Path]:
    for base in paths:
        for path in sorted((root / base).rglob("*")):
            rel = path.relative_to(root).parts
            if path.is_file() and not any(part in exclude for part in rel):
                yield path


def check_sizes(root: Path, config: Mapping[str, Any]) -> list[Violation]:
    """Arquivos Python acima do limite falham; acima do aviso, só avisam."""
    found: list[Violation] = []
    for path in _files(root, config["size-paths"], ()):
        if path.suffix != ".py":
            continue
        lines = len(path.read_text(encoding="utf-8").splitlines())
        rel = str(path.relative_to(root))
        if lines > config["max-file-lines"]:
            found.append(
                Violation(rel, f"{lines} linhas (máx. {config['max-file-lines']}); divida")
            )
        elif lines > config["warn-file-lines"]:
            found.append(Violation(rel, f"{lines} linhas; considere dividir", blocking=False))
    return found


def forbidden_terms(root: Path, env: Mapping[str, str]) -> list[str]:
    """Termos proibidos vindos do ambiente e do arquivo local; nunca do próprio repo."""
    raw = env.get("HERMES_FORBIDDEN_LITERALS", "")
    local = root / FORBIDDEN_FILE
    if local.is_file():
        raw += "\n" + local.read_text(encoding="utf-8")
    return sorted({t.strip().lower() for t in re.split(r"[,\n]", raw) if t.strip()})


def check_literals(root: Path, config: Mapping[str, Any], terms: Sequence[str]) -> list[Violation]:
    """Nenhum termo proibido pode aparecer em arquivo versionável."""
    found: list[Violation] = []
    exclude = (*config["literal-exclude"], FORBIDDEN_FILE)
    for path in _files(root, config["literal-paths"], exclude):
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        rel = str(path.relative_to(root))
        found.extend(Violation(rel, "contém termo proibido") for t in terms if t in text)
    return found


def _run_steps(workflow: Any) -> Iterator[tuple[str, str]]:
    for job_name, job in (workflow.get("jobs") or {}).items():
        for index, step in enumerate(job.get("steps") or []):
            if "run" in step:
                yield f"{job_name}.steps[{index}]", str(step["run"])


def check_workflows(root: Path, config: Mapping[str, Any]) -> list[Violation]:
    """Cada ``run:`` é uma única chamada, sem encadeamento, pipes ou controle de fluxo."""
    found: list[Violation] = []
    yaml = YAML(typ="safe", pure=True)
    for path in _files(root, config["workflow-paths"], ()):
        if path.suffix not in {".yml", ".yaml"}:
            continue
        for where, command in _run_steps(yaml.load(path.read_text(encoding="utf-8"))):
            rel = f"{path.relative_to(root)}:{where}"
            if "\n" in command.strip() or _SHELL_LOGIC.search(command):
                found.append(Violation(rel, "lógica em run:; mova para o engine/CLI"))
            if _EXPR.search(command):
                found.append(Violation(rel, "expressão em run: (injeção); passe por env:"))
        found.extend(_unpinned_actions(root, path))
    return found


def _unpinned_actions(root: Path, path: Path) -> Iterator[Violation]:
    """Actions externas fixadas por SHA completo e comentadas com a versão (``# vX.Y.Z``)."""
    lines = path.read_text(encoding="utf-8").splitlines()
    for number, line in enumerate(lines, start=1):
        match = _USES.match(line)
        if match is None or match.group(1).startswith("./"):
            continue
        rel = f"{path.relative_to(root)}:{number}"
        if not _PINNED.search(match.group(1)):
            yield Violation(rel, "action sem SHA completo de commit; fixe por SHA")
        elif not _VERSION_NOTE.match(match.group(2)):
            yield Violation(rel, "action fixada sem a versão ao lado (# vX.Y.Z)")


def _report(violations: list[Violation]) -> int:
    for v in violations:
        prefix = "ERRO" if v.blocking else "AVISO"
        sys.stdout.write(f"{prefix} {v.location}: {v.message}\n")
    return 1 if any(v.blocking for v in violations) else 0


def main(argv: Sequence[str] | None = None, root: Path = ROOT) -> int:
    """Roda o guard pedido e devolve 0 (ok) ou 1 (violação bloqueante)."""
    parser = argparse.ArgumentParser(prog="guards")
    parser.add_argument("guard", choices=["size", "literals", "workflows", "changelog"])
    guard = parser.parse_args(argv).guard
    if guard == "changelog":
        return _report([Violation(CHANGELOG, m) for m in check_changelog(root)])
    config = _config(root)
    if guard == "size":
        return _report(check_sizes(root, config))
    if guard == "workflows":
        return _report(check_workflows(root, config))
    terms = forbidden_terms(root, os.environ)
    if not terms:
        # No CI, rodar sem termos seria um gate que passa calado: falha.
        blocking = bool(os.environ.get("CI"))
        return _report([Violation("guards", "HERMES_FORBIDDEN_LITERALS vazio", blocking)])
    return _report(check_literals(root, config, terms))


if __name__ == "__main__":
    raise SystemExit(main())
