"""Textos dos PRs e comentários que o Hermes abre (promoção, candidata, produção, rollback).

Todos com a mesma identidade (``domain/branding``): o dev reconhece de longe que é o Hermes, de
qual organização, o que o PR faz e o que se espera dele.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

from hermes.domain.branding import Alert, Brand, alert, cell, details, document, table
from hermes.domain.promotion import EnvSpec
from hermes.domain.release import Acceptance, Candidate, rc_tags
from hermes.domain.reviewers import mentions
from hermes.domain.trail import Stage, StageKind, StageState, path_line, stage_of, step_label

__all__ = [
    "Extras",
    "ImageRow",
    "ManualRequest",
    "auto_merge_warning",
    "candidate_body",
    "candidate_rows",
    "image_section",
    "left_out_lines",
    "left_out_rows",
    "production_body",
    "promotion_body",
    "rollback_body",
    "superseded_comment",
    "title_suffix",
    "with_before",
    "withdrawn_comment",
]

_NOTHING: Mapping[str, str] = {}
_DO_NOT_EDIT = "aberto automaticamente: não edite os arquivos deste PR à mão"


@dataclass(frozen=True)
class ImageRow:
    """Uma imagem no PR: target, versão (se houver), imagem e digest."""

    target: str
    image: str
    digest: str
    version: str | None = None
    left_out: str = ""
    """Motivo de o target ficar fora do PR (vazio = ele vai)."""
    before: str | None = None
    """Versão que o ambiente tem hoje (``None`` = nenhuma ou desconhecida)."""

    @property
    def change(self) -> str:
        """``1.3.2 → 1.4.0`` (ou só a versão nova, quando não há anterior diferente)."""
        if self.before and self.version and self.before != self.version:
            return f"{self.before} → {self.version}"
        return self.version or "—"


def left_out_rows(left_out: Mapping[str, str]) -> list[ImageRow]:
    """Linhas dos targets que ficaram de fora."""
    return [ImageRow(t, "", "", left_out=why) for t, why in sorted(left_out.items())]


@dataclass(frozen=True)
class Extras:
    """O que só alguns PRs têm: pedido manual, targets de fora, avisos REL003 e o caminho."""

    requested: "ManualRequest | None" = None
    left_out: Mapping[str, str] = field(default_factory=dict)
    taken: Sequence[str] = ()
    path: Sequence[Stage] = ()
    target: EnvSpec | None = None
    """Ambiente de destino da candidata, para a tabela *O que acontece*."""


@dataclass(frozen=True)
class ManualRequest:
    """Promoção pedida à mão (Actions ou portal): quem pediu e por quê."""

    actor: str
    reason: str = ""


def _requested(request: ManualRequest | None) -> str:
    """Alerta com quem pediu a promoção e o motivo (vazio na cadeia automática)."""
    if request is None:
        return ""
    reason = cell(request.reason) if request.reason.strip() else "não informado"
    return alert(
        Alert.TIP,
        f"**Pedida sob demanda** por @{cell(request.actor)}. Motivo: {reason}.\n\n"
        "Os gates continuam neste PR: `Hermes CI`, aprovações e congelamento.",
    )


def _short(digest: str) -> str:
    return f"`{digest.removeprefix('sha256:')[:12]}`"


def image_section(rows: Sequence[ImageRow]) -> str:
    gone = {r.target: r.left_out for r in rows if r.left_out}
    ordered = sorted((r for r in rows if not r.left_out), key=lambda r: r.target)
    summary = table(
        ["Target", "Versão", "Digest"],
        [[f"`{r.target}`", r.change, _short(r.digest)] for r in ordered],
    )
    full = "\n".join(f"{r.image}@{r.digest}" for r in ordered)
    refs = details("Referências completas (imagem@digest)", f"```\n{full}\n```")
    return "\n\n".join(p for p in (summary, refs, _left_out(gone)) if p)


def _facts(pairs: Sequence[tuple[str, str]]) -> str:
    """Resumo numa linha: cada fato é uma coluna."""
    return table([k for k, _ in pairs], [[v for _, v in pairs]])


def with_before(rows: Sequence[ImageRow], before: Mapping[str, str]) -> list[ImageRow]:
    """As linhas com a versão que o ambiente de destino tem hoje."""
    return [replace(r, before=before.get(r.target)) for r in rows]


def title_suffix(path: Sequence[Stage], kind: StageKind, env: str, rows: Sequence[ImageRow]) -> str:
    """`` · etapa 3/5 · loja-api 1.3.2 → 1.4.0`` para o fim do título (vazio sem etapa)."""
    moves = [f"{r.target} {r.change}" for r in rows if not r.left_out and r.version]
    if len(moves) > 2:
        moves = [*moves[:2], f"+{len(moves) - 2}"]
    parts = [p for p in (step_label(path, kind, env), ", ".join(moves)) if p]
    return "".join(f" · {p}" for p in parts)


def _journey(path: Sequence[Stage], kind: StageKind, env: str) -> str:
    """``**Caminho (etapa 3/5):** código ✅ → dev ✅ → homolog ⏳ → candidata ○ → prod ○``."""
    index = stage_of(path, kind, env)
    if index is None:
        return ""
    states = [
        StageState.DONE if i < index else StageState.WAITING if i == index else StageState.TODO
        for i in range(len(path))
    ]
    return f"**Caminho ({step_label(path, kind, env)}):** {path_line(path, states)}"


def _guide(path: Sequence[Stage], kind: StageKind, env: EnvSpec) -> str:
    """Quem aprova, o que acontece depois do merge e como voltar atrás."""
    index = stage_of(path, kind, env.name)
    after = path[index + 1] if index is not None and index + 1 < len(path) else None
    nxt = f" e o Hermes abre a próxima etapa (**{after.label}**)" if after else ""
    if kind is StageKind.CANDIDATE:
        who = f"{mentions(env.acceptance_approvers)}, exceto quem abriu o PR"
        then = f"o Hermes abre a promoção para `{env.name}`, que pede a aprovação de produção"
        back = f"feche o PR para reprovar: nada muda em `{env.name}`"
    else:
        smoke = ", o smoke roda" if env.smoke else ""
        then = f"`{env.name}` passa a usar estes digests{smoke}{nxt}"
        back = f"rode o workflow **hermes-rollback** para `{env.name}` (volta ao digest anterior)"
        if env.production:
            who = f"{mentions(env.approvers)}, exceto quem abriu o PR"
            then += "; o Hermes grava a tag de versão e o Release de cada target"
        elif env.automatic:
            who = "ninguém: entra sozinho com o `Hermes CI` verde"
        else:
            who = "qualquer pessoa com acesso de escrita faz o merge"
    rows = [["Quem aprova", who], ["Depois do merge", then], ["Para voltar atrás", back]]
    return table(["", ""], rows)


def left_out_lines(left_out: Mapping[str, str]) -> list[str]:
    """Linhas de log dos targets que ficaram de fora (viram anotação no Actions)."""
    return [f"⚠ {target} ficou de fora: {why}" for target, why in sorted(left_out.items())]


def _left_out(left_out: Mapping[str, str]) -> str:
    """Alerta do PR com os targets que ficaram de fora e por quê (vazio = nenhum)."""
    if not left_out:
        return ""
    rows = [[f"`{cell(t)}`", cell(why)] for t, why in sorted(left_out.items())]
    intro = alert(Alert.WARNING, "**Fora deste PR.** Nada some em silêncio: veja o motivo.")
    return f"{intro}\n\n{table(['Target', 'Motivo'], rows)}"


def _taken(notices: Sequence[str]) -> str:
    """O que a liberação faz com versões já liberadas (REL003; vazio = nenhuma)."""
    if not notices:
        return ""
    lines = "\n".join(f"- {cell(n)}" for n in notices)
    return alert(Alert.NOTE, f"**Versão já liberada (REL003).**\n\n{lines}")


def promotion_body(
    brand: Brand,
    env: EnvSpec,
    origin: str,
    sha: str,
    rows: Sequence[ImageRow],
    extras: Extras = Extras(),
) -> str:
    """PR que leva as imagens para o próximo ambiente."""
    requested, path = extras.requested, extras.path
    if env.production:
        gate = alert(
            Alert.IMPORTANT,
            "**Produção.** O `Hermes CI` só passa com a aprovação de um aprovador permitido "
            f"({mentions(env.approvers)}) que não seja o autor deste PR.",
        )
    elif env.automatic:
        gate = alert(
            Alert.NOTE,
            "**Auto-merge pedido.** Entra sozinho quando o `Hermes CI` passar. Se o "
            "repositório não permitir auto-merge, o log da entrega avisa e o merge é manual.",
        )
    else:
        gate = alert(Alert.NOTE, "**Promoção manual.** Faça o merge para promover.")
    facts = _facts([("Ambiente", f"`{env.name}`"), ("Origem", origin), ("Commit", f"`{sha[:7]}`")])
    return document(
        brand,
        f"Promoção para {env.name}",
        [
            gate,
            _journey(path, StageKind.ENV, env.name),
            _requested(requested),
            facts,
            "#### Imagens",
            image_section(rows),
            "#### O que acontece",
            _guide(path, StageKind.ENV, env),
        ],
        kicker="mesma imagem do build, sem reconstruir",
        note=_DO_NOT_EDIT,
    )


def candidate_rows(candidate: Candidate) -> list[ImageRow]:
    """Imagens congeladas na candidata, com a versão de cada target."""
    return [
        ImageRow(t, ref.image, ref.digest, candidate.versions.get(t))
        for t, ref in candidate.digests.items()
    ]


def candidate_tags(candidate: Candidate) -> str:
    """Etiqueta da candidata nas imagens: ``v0.4.0-rc.10`` (``rc.10`` sem versão). Com targets
    de versões diferentes, cada imagem leva a sua (as versões estão na tabela Imagens)."""
    tags = {rc_tags(candidate.number, candidate.versions.get(t))[0] for t in candidate.digests}
    if len(tags) > 1:
        return f"`v<versão>-rc.{candidate.number}` em cada imagem (versões em Imagens)"
    return f"`{next(iter(tags), f'rc.{candidate.number}')}`"


def candidate_body(
    brand: Brand,
    candidate: Candidate,
    acceptance: str,
    extras: Extras = Extras(),
) -> str:
    """PR da candidata: o aceite (UAT) é a aprovação deste PR (``taken``: avisos REL003)."""
    requested, left_out, taken, path = extras.requested, extras.left_out, extras.taken, extras.path
    number, sha = candidate.number, candidate.commit
    source, target = candidate.source, candidate.target
    steps = (
        f"1. Valide as imagens abaixo em **{source}**.\n"
        f"2. Aprove este PR para dar o aceite ({acceptance}).\n"
        "3. Para reprovar, feche o PR.\n"
        f"4. Depois do merge, o Hermes abre a promoção para **{target}**."
    )
    facts = _facts(
        [
            ("Candidata", f"**{number}**"),
            ("Caminho", f"`{source}` → `{target}`"),
            ("Etiqueta", f"{candidate_tags(candidate)} (o deploy segue por digest)"),
            ("Commit", f"`{sha[:7]}`"),
        ]
    )
    intro = alert(
        Alert.IMPORTANT, f"**Aceite (UAT) necessário.** Só o que está aqui vai para {target}."
    )
    return document(
        brand,
        f"Candidata {number} para {target}",
        [
            intro,
            _journey(path, StageKind.CANDIDATE, target),
            _taken(taken),
            _requested(requested),
            facts,
            "#### Como dar o aceite",
            steps,
            "#### Imagens",
            image_section([*candidate_rows(candidate), *left_out_rows(left_out)]),
            *(
                ["#### O que acontece", _guide(path, StageKind.CANDIDATE, extras.target)]
                if extras.target is not None
                else []
            ),
        ],
        kicker=f"imagens fixadas para {target}: nada muda até o aceite",
        note=_DO_NOT_EDIT,
    )


def production_body(
    brand: Brand,
    target: EnvSpec,
    acceptance: Acceptance,
    rows: Sequence[ImageRow],
    extras: Extras = Extras(),
) -> str:
    """PR de produção a partir da candidata aceita (``taken``: avisos REL003)."""
    taken, path = extras.taken, extras.path
    number, accepted, acceptance_pr = acceptance.number, acceptance.accepted_by, acceptance.pr
    gate = alert(
        Alert.IMPORTANT,
        "**Produção.** O `Hermes CI` só passa com a aprovação de um aprovador permitido "
        f"({mentions(target.approvers)}) que não seja o autor. Depois do merge, o Hermes grava "
        "as tags de versão e o Release.",
    )
    facts = _facts(
        [
            ("Ambiente", f"`{target.name}`"),
            ("Candidata", f"**{number}**"),
            ("Aceite", f"{', '.join(accepted)} no PR #{acceptance_pr}"),
        ]
    )
    return document(
        brand,
        f"Promoção para {target.name} com a candidata {number}",
        [
            gate,
            _journey(path, StageKind.ENV, target.name),
            _taken(taken),
            facts,
            "#### Imagens",
            image_section(rows),
            "#### O que acontece",
            _guide(path, StageKind.ENV, target),
        ],
        kicker="liberação para produção",
        note=_DO_NOT_EDIT,
    )


def _quarantine_guide(brand: Brand) -> str:
    """Link do guia de liberar da quarentena (sem documentação configurada, o nome dele)."""
    if not brand.docs:
        return 'guia "Liberar da quarentena" da documentação'
    return f"[guia Liberar da quarentena]({brand.docs.rstrip('/')}/guias/liberar-quarentena/)"


def rollback_body(brand: Brand, env: EnvSpec, reason: str, files: Mapping[str, str | None]) -> str:
    """PR de rollback: volta o ambiente ao digest anterior."""
    how = "entra sozinho quando o `Hermes CI` passar" if env.automatic else "faça o merge"
    if env.production:
        how = f"precisa da aprovação de um aprovador permitido ({mentions(env.approvers)})"
    warn = alert(
        Alert.WARNING,
        f"**Rollback de {env.name}.** Volta para um digest que o ambiente já usou; {how}. "
        "Depois do merge, a cadeia para até o próximo build e o digest que sai fica em quarentena: "
        f"só volta a este ambiente com liberação por PR ({_quarantine_guide(brand)}).",
    )
    rows = [
        [f"`{p}`", "removido (descrevia o digest que sai)" if files[p] is None else "restaurado"]
        for p in sorted(files)
    ]
    return document(
        brand,
        f"Rollback de {env.name}",
        [warn, _facts([("Motivo", cell(reason))]), "#### Arquivos", table(["Arquivo", ""], rows)],
        kicker="volta para a versão anterior",
        note=_DO_NOT_EDIT,
    )


def superseded_comment(brand: Brand, note: str, left_out: Mapping[str, str] = _NOTHING) -> str:
    """Comentário no PR do Hermes fechado porque um mais novo o substituiu (``left_out``: o que
    deste PR não seguiu no novo, e por quê)."""
    return document(
        brand,
        "PR substituído",
        [
            alert(Alert.NOTE, f"{note} Nada a fazer aqui: acompanhe o PR mais novo."),
            _left_out(left_out),
        ],
    )


def withdrawn_comment(brand: Brand, number: int) -> str:
    """Comentário no PR aberto por uma execução mais antiga do que a que abriu o ``number``."""
    note = f"Retirado: o #{number} é de um commit mais novo e leva os mesmos targets."
    return document(brand, "PR retirado", [alert(Alert.NOTE, note)])


def auto_merge_warning(number: int, error: str) -> str:
    """Linha de log quando o GitHub recusa o auto-merge: o que houve e o que fazer."""
    if "not allowed" in error.lower():
        why = "o repositório não permite auto-merge (Settings → Allow auto-merge)"
    else:
        why = f"o GitHub recusou ({error})"
    return (
        f"⚠ PR #{number}: auto-merge não ligou: {why}. Faça o merge manual ou rode hermes setup org"
    )
