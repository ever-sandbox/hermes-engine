"""Textos dos PRs e comentários que o Hermes abre (promoção, candidata, produção, rollback).

Todos com a mesma identidade (``domain/branding``): o dev reconhece de longe que é o Hermes, de
qual organização, o que o PR faz e o que se espera dele.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from hermes.domain.branding import Alert, Brand, alert, cell, details, document, table
from hermes.domain.promotion import EnvSpec
from hermes.domain.release import Candidate
from hermes.domain.reviewers import mentions

__all__ = [
    "ImageRow",
    "ManualRequest",
    "auto_merge_warning",
    "candidate_body",
    "candidate_rows",
    "image_section",
    "production_body",
    "promotion_body",
    "rollback_body",
    "superseded_comment",
]

_DO_NOT_EDIT = "aberto automaticamente: não edite os arquivos deste PR à mão"


@dataclass(frozen=True)
class ImageRow:
    """Uma imagem no PR: target, versão (se houver), imagem e digest."""

    target: str
    image: str
    digest: str
    version: str | None = None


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
    ordered = sorted(rows, key=lambda r: r.target)
    summary = table(
        ["Target", "Versão", "Digest"],
        [[f"`{r.target}`", r.version or "—", _short(r.digest)] for r in ordered],
    )
    full = "\n".join(f"{r.image}@{r.digest}" for r in ordered)
    return f"{summary}\n\n" + details("Referências completas (imagem@digest)", f"```\n{full}\n```")


def _facts(pairs: Sequence[tuple[str, str]]) -> str:
    """Resumo numa linha: cada fato é uma coluna."""
    return table([k for k, _ in pairs], [[v for _, v in pairs]])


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
        [gate, _requested(requested), facts, "#### Imagens", image_section(rows)],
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
) -> str:
    """PR da candidata: o aceite (UAT) é a aprovação deste PR."""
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
            _requested(requested),
            facts,
            "#### Como dar o aceite",
            steps,
            "#### Imagens",
            image_section(candidate_rows(candidate)),
        ],
        kicker="foto congelada do que vai para produção",
        note=_DO_NOT_EDIT,
    )


def production_body(
    brand: Brand,
    number: int,
    target: EnvSpec,
    accepted: Sequence[str],
    acceptance_pr: int,
    rows: Sequence[ImageRow],
) -> str:
    """PR de produção a partir da candidata aceita."""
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
        [gate, facts, "#### Imagens", image_section(rows)],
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
        f"**Rollback de {env.name}.** Volta o ambiente para o digest anterior; {how}. "
        "Depois do merge, a cadeia de promoção para até o próximo build.",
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


def superseded_comment(brand: Brand, note: str) -> str:
    """Comentário no PR do Hermes fechado porque um mais novo o substituiu."""
    return document(
        brand,
        "PR substituído",
        [alert(Alert.NOTE, f"{note} Nada a fazer aqui: acompanhe o PR mais novo.")],
    )


def auto_merge_warning(number: int, error: str) -> str:
    """Linha de log quando o GitHub recusa o auto-merge: o que houve e o que fazer."""
    if "not allowed" in error.lower():
        why = "o repositório não permite auto-merge (Settings → Allow auto-merge)"
    else:
        why = f"o GitHub recusou ({error})"
    return (
        f"⚠ PR #{number}: auto-merge não ligou: {why}. Faça o merge manual ou rode hermes setup org"
    )
