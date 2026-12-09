"""Skills de IA do ``hermes novo``: ``AGENTS.md`` (fonte única), ``CLAUDE.md``, skills do Claude
Code e instruções do Copilot, todos gerados dos mesmos fragmentos em ``templates/ai/``.

Cada regra é escrita uma vez (``regras.md.tmpl``, ``stack-*.md.tmpl``, ``infra.md.tmpl``,
``banco.md.tmpl``) e entra no ``AGENTS.md`` e nas instruções do Copilot: os dois não divergem.
"""

import posixpath
from collections.abc import Mapping, Sequence

from hermes.adapters.worktree import read_template
from hermes.contracts.new_repo import NewRepoSpec
from hermes.domain.new_repo import Owners, PlannedTarget, stacks_of
from hermes.domain.recipes import repo_image_path
from hermes.domain.targets import Stack
from hermes.services.new_repo_context import NewRepoContext
from hermes.services.new_repo_local import targets_table, tipo_texto
from hermes.services.scaffold import fill_template

__all__ = ["MONOREPO_SKILLS", "SKILLS", "ai_files"]

Targets = Sequence[PlannedTarget]
SKILLS = ("nova-migracao", "revisar-antes-do-pr")
"""Skills de todo repositório novo."""
MONOREPO_SKILLS = ("novo-target", "novo-bounded-context")
"""Só no monorepo: no single repo o target da raiz engoliria um target novo."""
_STACK_TITLES = {Stack.DOTNET: ".NET", Stack.JAVA: "Java", Stack.ANGULAR: "Angular"}
_SKILL_SUMMARY = {
    "novo-target": "cria um target (serviço .NET/Java ou app Angular) completo no padrão",
    "novo-bounded-context": "cria um bounded context com README e o primeiro subtarget",
    "nova-migracao": "changeSet Liquibase com rollback, expandir e contrair",
    "revisar-antes-do-pr": "os checks do Hermes CI antes de abrir o PR",
}


def _fragment(name: str, values: Mapping[str, str]) -> str:
    return fill_template(read_template(f"ai/{name}.md.tmpl"), values).rstrip("\n")


def _glob(targets: Targets) -> str:
    """``applyTo`` do Copilot: as pastas dos targets (no single, o repositório inteiro)."""
    if any(not t.path for t in targets):
        return "**"
    return ",".join(f"{t.path}/**" for t in targets)


def _owners_table(owners: Owners, monorepo: bool, banco: bool) -> str:
    rows = ["| Área | Time |", "|---|---|"]
    rows.append(
        f"| {'Targets em `apps/`' if monorepo else 'Código do target'} | "
        f"`{owners.at(owners.squad)}` (substituto: `{owners.at(owners.lead)}`) |"
    )
    rows.append(
        f"| Release e candidatas (`infra/releases/`) | `{owners.at(owners.release_manager)}` |"
    )
    if banco:
        rows.append(
            f"| Banco (`infra/database/`) | `{owners.at(owners.squad)}` e "
            f"`{owners.at('banco-de-dados')}` |"
        )
    rows.append(
        f"| Kubernetes (`infra/kubernetes/`) | `{owners.at(owners.squad)}` e `{owners.at('sre')}` |"
    )
    rows.append(
        f"| `hermes.yml`, `.github/`, `docs/adr/` | `{owners.at('devops')}` e "
        f"`{owners.at(owners.lead)}` |"
    )
    return "\n".join(rows)


def _instructions(targets: Targets, values: Mapping[str, str]) -> dict[str, str]:
    """``.github/instructions/<área>.instructions.md`` com ``applyTo`` e o fragmento da área."""
    files: dict[str, str] = {}
    for stack in stacks_of(targets):
        scope = _glob([t for t in targets if t.stack is stack])
        body = _fragment(f"stack-{stack.value}", values)
        files[f".github/instructions/{stack.value}.instructions.md"] = (
            f'---\napplyTo: "{scope}"\n---\n{body}\n'
        )
    files[".github/instructions/infra.instructions.md"] = (
        f'---\napplyTo: "infra/kubernetes/**"\n---\n{_fragment("infra", values)}\n'
    )
    if any(t.banco for t in targets):
        files[".github/instructions/banco.instructions.md"] = (
            f'---\napplyTo: "infra/database/**"\n---\n{_fragment("banco", values)}\n'
        )
    return files


def _stacks_section(targets: Targets, values: Mapping[str, str]) -> str:
    parts = ["## Por stack"]
    for stack in stacks_of(targets):
        parts.append(f"### {_STACK_TITLES[stack]}\n\n{_fragment(f'stack-{stack.value}', values)}")
    parts.append(f"### Kubernetes\n\n{_fragment('infra', values)}")
    return "\n\n".join(parts) + "\n"


def ai_files(
    spec: NewRepoSpec, ctx: NewRepoContext, targets: Targets, owners: Owners
) -> dict[str, str]:
    """``AGENTS.md``, ``CLAUDE.md``, ``.claude/skills/*`` e as instruções do Copilot."""
    monorepo = spec.tipo == "monorepo"
    banco = any(t.banco for t in targets)
    skills = (*MONOREPO_SKILLS, *SKILLS) if monorepo else SKILLS
    values = {
        "REPO": spec.nome,
        "PRODUTO": spec.produto,
        "EXEMPLO_ALVO": targets[0].id,
        "IMAGENS": posixpath.join(ctx.registry, repo_image_path(spec.nome)),
        "SQUAD": owners.at(owners.squad),
    }
    regras = _fragment("regras", values)
    agents_values = {
        **values,
        "TIPO_TEXTO": tipo_texto(spec),
        "TABELA_ALVOS": targets_table(targets),
        "LAYOUT": _fragment("layout-monorepo" if monorepo else "layout-single", values),
        "REGRAS": regras,
        "STACKS": _stacks_section(targets, values),
        "BANCO": _fragment("banco", values) + "\n" if banco else "",
        "OWNERS": _owners_table(owners, monorepo, banco),
        "SKILLS": "\n".join(
            f"- `.claude/skills/{name}/SKILL.md`: {_SKILL_SUMMARY[name]}." for name in skills
        ),
    }
    files = {
        "AGENTS.md": fill_template(read_template("ai/AGENTS.md.tmpl"), agents_values),
        "CLAUDE.md": read_template("ai/CLAUDE.md.tmpl"),
        ".github/copilot-instructions.md": fill_template(
            read_template("ai/copilot-instructions.md.tmpl"), {**values, "REGRAS": regras}
        ),
    }
    for name in skills:
        files[f".claude/skills/{name}/SKILL.md"] = fill_template(
            read_template(f"ai/skills/{name}.md.tmpl"), values
        )
    files.update(_instructions(targets, values))
    return files
