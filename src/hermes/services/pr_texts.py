"""Textos dos PRs e comentários que o Hermes abre (promoção, candidata, produção, rollback).

Todos com a mesma identidade (``domain/branding``): o dev reconhece de longe que é o Hermes, de
qual organização, o que o PR faz e o que se espera dele.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from hermes.domain.branding import Alert, Brand, alert, cell, details, document, table
from hermes.domain.promotion import EnvSpec
from hermes.domain.release import Acceptance, Candidate
from hermes.domain.reviewers import mentions

__all__ = [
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


def left_out_rows(left_out: Mapping[str, str]) -> list[ImageRow]:
    """Linhas dos targets que ficaram de fora."""
    return [ImageRow(t, "", "", left_out=why) for t, why in sorted(left_out.items())]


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
        [[f"`{r.target}`", r.version or "—", _short(r.digest)] for r in ordered],
    )
    full = "\n".join(f"{r.image}@{r.digest}" for r in ordered)
    refs = details("Referências completas (imagem@digest)", f"```\n{full}\n```")
    return "\n\n".join(p for p in (summary, refs, _left_out(gone)) if p)


def _facts(pairs: Sequence[tuple[str, str]]) -> str:
    """Resumo numa linha: cada fato é uma coluna."""
    return table([k for k, _ in pairs], [[v for _, v in pairs]])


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
    """Alerta das versões já liberadas com outro conteúdo (REL003; vazio = nenhuma)."""
    if not notices:
        return ""
    lines = "\n".join(f"- {cell(n)}" for n in notices)
    return alert(Alert.WARNING, f"**Versão já liberada (REL003).**\n\n{lines}")


def promotion_body(
    brand: Brand,
    env: EnvSpec,
    origin: str,
    sha: str,
    rows: Sequence[ImageRow],
    requested: ManualRequest | None = None,
) -> str:
    """PR que leva as imagens para o próximo ambiente."""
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
            _requested(requested),
            facts,
            "#### Imagens",
            image_section(rows),
        ],
        kicker="mesma imagem do build, sem reconstruir",
        note=_DO_NOT_EDIT,
    )


def candidate_rows(candidate: Candidate) -> list[ImageRow]:
    """Imagens congeladas na candidata, com a versão de cada target."""
    return [
        ImageRow(t, image, digest, candidate.versions.get(t))
        for t, (image, digest) in candidate.digests.items()
    ]


def candidate_body(
    brand: Brand,
    candidate: Candidate,
    acceptance: str,
    requested: ManualRequest | None = None,
    left_out: Mapping[str, str] = _NOTHING,
    taken: Sequence[str] = (),
) -> str:
    """PR da candidata: o aceite (UAT) é a aprovação deste PR (``taken``: avisos REL003)."""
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
            ("Etiquetas", f"`rc.{number}` e `vX.Y.Z-rc.{number}` (o deploy segue por digest)"),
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
            _taken(taken),
            _requested(requested),
            facts,
            "#### Como dar o aceite",
            steps,
            "#### Imagens",
            image_section([*candidate_rows(candidate), *left_out_rows(left_out)]),
        ],
        kicker="foto congelada do que vai para produção",
        note=_DO_NOT_EDIT,
    )


def production_body(
    brand: Brand,
    target: EnvSpec,
    acceptance: Acceptance,
    rows: Sequence[ImageRow],
    taken: Sequence[str] = (),
) -> str:
    """PR de produção a partir da candidata aceita (``taken``: avisos REL003)."""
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
        [gate, _taken(taken), facts, "#### Imagens", image_section(rows)],
        kicker="liberação para produção",
        note=_DO_NOT_EDIT,
    )


def rollback_body(brand: Brand, env: EnvSpec, reason: str, files: Mapping[str, str | None]) -> str:
    """PR de rollback: volta o ambiente ao digest anterior."""
    how = "entra sozinho quando o `Hermes CI` passar" if env.automatic else "faça o merge"
    if env.production:
        how = f"precisa da aprovação de um aprovador permitido ({mentions(env.approvers)})"
    warn = alert(
        Alert.WARNING,
        f"**Rollback de {env.name}.** Volta para um digest que o ambiente já usou; {how}. "
        "Depois do merge, a cadeia para até o próximo build e o digest que sai fica em quarentena: "
        "só volta a este ambiente com liberação por PR (`hermes quarentena`).",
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
