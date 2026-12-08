"""Seções do ``CHANGELOG.md``: o texto da Release de cada tag ``hermes/vX.Y.Z``.

    python -m tools.changelog hermes/v0.41.0 --repo dono/repo --saida notas.md

Escreve a seção da versão (sem o título) em ``--saida``. Links relativos (``docs/...``) viram
links para o arquivo na tag, porque o corpo da Release não resolve caminho relativo. Uma ``-rc.N``
sem seção própria usa a seção da versão estável. Versão sem seção falha: a Release não sai sem
changelog.
"""

import argparse
import re
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

__all__ = ["check_changelog", "main", "parse_version", "release_notes", "sections", "unwrap"]

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = "CHANGELOG.md"
_HEADING = re.compile(r"^## v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)(?:\s|$)")
_VERSION = re.compile(r"^(?:hermes/)?v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)$")
_RELATIVE_LINK = re.compile(r"\]\((?![a-z][a-z0-9+.-]*:|#|/)([^)\s]+)\)")
# Começo de bloco: não é continuação da linha de cima.
_BLOCK_START = re.compile(r"^(?:[-*+>|#]|\d+\.\s|```)")


def parse_version(raw: str) -> str:
    """``hermes/v0.41.0``, ``v0.41.0`` ou ``0.41.0`` -> ``0.41.0``."""
    match = _VERSION.match(raw.strip())
    if match is None:
        raise ValueError(f"versão inválida: {raw!r} (use hermes/vX.Y.Z ou X.Y.Z)")
    return match.group(1)


def sections(text: str) -> dict[str, str]:
    """Versão -> corpo da seção ``## vX.Y.Z``, sem o título e sem linhas em branco nas pontas."""
    found: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            match = _HEADING.match(line)
            current = found.setdefault(match.group(1), []) if match else None
        elif current is not None:
            current.append(line)
    return {version: "\n".join(lines).strip() for version, lines in found.items()}


def unwrap(body: str) -> str:
    """Junta as linhas quebradas só para caber em 100 colunas.

    O corpo da Release, como o de um comentário, transforma cada quebra de linha em ``<br>``.
    """
    lines: list[str] = []
    fenced = False
    for line in body.splitlines():
        text = line.strip()
        if text.startswith("```"):
            fenced = not fenced
        previous = lines[-1].strip() if lines else ""
        joins = text and previous and not fenced and not _BLOCK_START.match(text)
        if joins and not previous.startswith(("#", "|", "```")):
            lines[-1] = f"{lines[-1]} {text}"
        else:
            lines.append(line)
    return "\n".join(lines)


def release_notes(text: str, raw_version: str, repo: str = "") -> str:
    """Corpo da Release da versão; com ``repo``, links relativos apontam para a tag."""
    version = parse_version(raw_version)
    known = sections(text)
    body = known.get(version) or known.get(version.split("-", 1)[0], "")
    if not body:
        raise LookupError(
            f"CHANGELOG.md sem a seção '## v{version}': escreva o que muda para o dev "
            "antes de publicar a versão"
        )
    if repo:
        base = f"https://github.com/{repo}/blob/hermes/v{version}/"
        body = _RELATIVE_LINK.sub(lambda m: f"]({base}{m.group(1)})", body)
    return unwrap(body) + "\n"


def check_changelog(root: Path) -> list[str]:
    """A versão do ``pyproject.toml`` precisa de seção no changelog (bump sem changelog falha)."""
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    version = str(project["project"]["version"])
    path = root / CHANGELOG
    if not path.is_file():
        return [f"{CHANGELOG} não existe"]
    if version not in sections(path.read_text(encoding="utf-8")):
        return [
            f"{CHANGELOG}: a versão {version} do pyproject.toml não tem a seção '## v{version}'. "
            "Renomeie 'Em desenvolvimento' para a versão (com a data) e abra uma nova"
        ]
    return []


def main(argv: Sequence[str] | None = None, root: Path = ROOT) -> int:
    """Escreve as notas da versão; 1 se a versão não tem seção no changelog."""
    parser = argparse.ArgumentParser(prog="changelog")
    parser.add_argument("versao", help="hermes/vX.Y.Z, vX.Y.Z ou X.Y.Z")
    parser.add_argument("--repo", default="", help="dono/repo, para os links da Release")
    parser.add_argument("--saida", type=Path, help="arquivo de saída (padrão: stdout)")
    args = parser.parse_args(argv)
    try:
        notes = release_notes(
            (root / CHANGELOG).read_text(encoding="utf-8"), args.versao, args.repo
        )
    except (ValueError, LookupError) as error:
        sys.stderr.write(f"ERRO {error}\n")
        return 1
    if args.saida is None:
        sys.stdout.write(notes)
    else:
        args.saida.write_text(notes, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
