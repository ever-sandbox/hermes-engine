"""Textos do ``hermes novo``: o plano no terminal, o resumo Markdown da issue de pedido e o corpo
do PR de governança. Mesmos fatos nos três, para quem pede, quem aprova e quem revisa."""

from collections.abc import Mapping, Sequence

from hermes.contracts.new_repo import NewRepoSpec
from hermes.services.new_repo_apply import Applied, governance_branch
from hermes.services.new_repo_local import targets_table, tipo_texto

__all__ = [
    "PLAN_MARKER",
    "RESULT_MARKER",
    "SECURITY_PLAN",
    "governance_body",
    "plan_markdown",
    "plan_text",
    "result_markdown",
]

SECURITY_PLAN = (
    "repositório {visibilidade}, com auto-init e o conteúdo num commit normal por cima, sem force",
    "merge só por squash (título e corpo do PR), auto-merge e apagar a branch no merge",
    "secret scanning com push protection",
    "alertas do Dependabot e correções automáticas de segurança",
    "depois do aceite (merge do PR de governança): ruleset hermes-main com o check Hermes CI "
    "e environments dev, homolog e prod",
)
_QUEUE = {
    None: "fila de merge: a padrão da org (dá para escolher no hermes.yml, fila_de_merge)",
    True: "fila de merge ligada (fila_de_merge: true no hermes.yml; dá para desligar depois)",
    False: "fila de merge desligada por enquanto (fila_de_merge: false no hermes.yml; ligue "
    "depois trocando para true)",
}
PLAN_MARKER = "<!-- hermes-novo:plano -->"
RESULT_MARKER = "<!-- hermes-novo:resultado -->"


def _tree_lines(tree: Mapping[str, str]) -> list[str]:
    """Árvore resumida: arquivos da raiz e pastas de primeiro e segundo nível com a contagem."""
    groups: dict[str, int] = {}
    for path in tree:
        parts = path.split("/")
        key = path if len(parts) == 1 else "/".join(parts[:2]) + ("/" if len(parts) > 2 else "")
        groups[key] = groups.get(key, 0) + 1
    return [f"{key}  ({count})" if key.endswith("/") else key for key, count in groups.items()]


def _security(spec: NewRepoSpec) -> list[str]:
    return [line.format(visibilidade=spec.visibilidade) for line in SECURITY_PLAN] + [
        f"hermes.yml: nível {spec.seguranca.nivel}, modo {spec.seguranca.modo}",
        _QUEUE[spec.fila_de_merge],
    ]


def _teams(spec: NewRepoSpec, org: str) -> list[str]:
    return [
        f"squad: @{org}/{spec.team('squad')}",
        f"lead: @{org}/{spec.team('lead')}",
        f"release manager: @{org}/{spec.team('release_manager')}",
    ]


def plan_text(spec: NewRepoSpec, org: str, tree: Mapping[str, str]) -> str:
    """Plano para o terminal (sem ``--apply``)."""
    lines = [
        f"Repositório {org}/{spec.nome} ({tipo_texto(spec)}), pedido por @{spec.pedido_por}",
        "",
        "Targets:",
        *(
            f"  {t.id:28} {t.stack.value:8} porta {t.porta}{'  banco' if t.banco else ''}"
            for t in spec.planned_targets()
        ),
        "",
        "Times:",
        *(f"  {line}" for line in _teams(spec, org)),
        "",
        f"Arquivos ({len(tree)}):",
        *(f"  {line}" for line in _tree_lines(tree)),
        "",
        "Segurança:",
        *(f"  - {line}" for line in _security(spec)),
        "",
        f"Governança: PR em {org}/.github (branch {governance_branch(spec)}) acrescenta "
        f"{spec.nome} a governanca.repositorios",
    ]
    return "\n".join(lines) + "\n"


def plan_markdown(spec: NewRepoSpec, org: str, tree: Mapping[str, str]) -> str:
    """Resumo para a issue de pedido: o que será criado, protegido e quem aprova."""
    files = "\n".join(f"{path}" for path in tree)
    return (
        f"{PLAN_MARKER}\n"
        f"## Pedido: `{org}/{spec.nome}`\n\n"
        f"- **Tipo:** {tipo_texto(spec)}\n"
        f"- **Produto:** `{spec.produto}`, {spec.descricao or 'sem descrição'}\n"
        f"- **Visibilidade:** {spec.visibilidade}\n"
        f"- **Pedido por:** @{spec.pedido_por}\n\n"
        "### Targets\n\n"
        f"{targets_table(spec.planned_targets())}\n\n"
        "### Times (CODEOWNERS)\n\n"
        + "".join(f"- `{line}`\n" for line in _teams(spec, org))
        + "\n### O que fica protegido\n\n"
        + "".join(f"- {line}\n" for line in _security(spec))
        + "\n### Aceite\n\n"
        "Um admin da plataforma (que não seja quem pediu) comenta `/aprovar`. O Hermes cria o "
        "repositório e abre o PR de governança no `.github`; o merge desse PR liga o ruleset (e a "
        "fila de merge, se ligada).\n\n"
        f"<details><summary>Arquivos ({len(tree)})</summary>\n\n```text\n{files}\n```\n\n"
        "</details>\n"
    )


def governance_body(spec: NewRepoSpec, org: str, missing: Sequence[str] = ()) -> str:
    """Corpo do PR que acrescenta o repositório à governança."""
    teams = "".join(f"- `{line}`\n" for line in _teams(spec, org))
    absent = (
        f"\n**Times a criar antes do merge:** {', '.join(f'`{t}`' for t in missing)}.\n"
        if missing
        else ""
    )
    return (
        f"Acrescenta `{spec.nome}` a `governanca.repositorios` (repositório criado pelo "
        f"`hermes novo`, pedido por @{spec.pedido_por}).\n\n"
        "O merge deste PR é o aceite: a governança diária (`hermes setup org`) aplica no "
        "repositório o ruleset `hermes-main` com o check **Hermes CI**, a fila de merge (a do "
        "`hermes.yml` do repositório ou, sem ela, a da org) e os environments.\n\n"
        f"**Times do CODEOWNERS:**\n\n{teams}{absent}"
    )


def result_markdown(spec: NewRepoSpec, applied: Applied) -> str:
    """Comentário da issue depois do ``--apply``: links e próximos passos."""
    done = "".join(f"- {line}\n" for line in applied.lines)
    warnings = "".join(f"- ⚠ {line}\n" for line in applied.warnings)
    governance = applied.governance_pr or "(sem PR: veja os avisos)"
    return (
        f"{RESULT_MARKER}\n"
        f"## Repositório criado: [{spec.nome}]({applied.repo_url})\n\n"
        f"- **PR de governança:** {governance}\n\n"
        f"### O que foi feito\n\n{done}"
        + (f"\n### Avisos\n\n{warnings}" if warnings else "")
        + "\n### Próximos passos\n\n"
        "1. Faça o merge do PR de governança (liga o ruleset `hermes-main` e, se escolhida, a "
        "fila de merge).\n"
        "2. Clone o repositório e rode `make doctor`.\n"
        "3. Abra o primeiro PR pequeno; o Hermes CI roda nele.\n"
    )
