"""Textos do PR urgente de hotfix e do comentário nos PRs que ele substitui (ADR 0020)."""

from collections.abc import Sequence

from hermes.domain.branding import Alert, Brand, alert, cell, document, table
from hermes.domain.hotfix import HotfixRecord, record_path
from hermes.domain.reviewers import mentions
from hermes.services.pr_texts import ImageRow, image_section

__all__ = ["hotfix_body", "hotfix_superseded_comment", "line_superseded_comment"]


def _rows(record: HotfixRecord) -> list[ImageRow]:
    return [ImageRow(t, ref.image, ref.digest, ref.version) for t, ref in record.targets.items()]


def hotfix_body(
    brand: Brand, record: HotfixRecord, approvers: Sequence[str], frozen: bool = False
) -> str:
    """Corpo do PR urgente: o que é, o incidente, quem aprova e o prazo do pós-mortem."""
    who = mentions(approvers)
    gate = alert(
        Alert.CAUTION,
        f"**Hotfix para {record.environment}.** Leva a correção direto para produção, sem "
        "candidata. O `Hermes CI` só passa com a aprovação de um aprovador de hotfix "
        f"({who}) que não seja o autor deste PR nem quem declarou o hotfix "
        f"({cell(record.declarant)}).",
    )
    facts = table(
        ["Hotfix", "Incidente", "Declarado por", "PR de origem", "Commit"],
        [
            [
                f"**{record.number}**",
                f"`{cell(record.incident)}`",
                f"@{cell(record.declarant)}",
                f"#{record.pr}",
                f"`{record.commit[:7]}`",
            ]
        ],
    )
    posmortem = (
        f"O pós-mortem é obrigatório até **{record.posmortem_due:%d/%m/%Y %H:%M} UTC**. Para "
        f"registrar, abra um PR que só preenche `posmortem_url` (link `https://`) em "
        f"`{record_path(record.number)}`. Enquanto estiver vencido, nenhum hotfix novo entra."
    )
    sections = [gate, facts, f"**Motivo:** {cell(record.reason)}", "#### Imagens"]
    sections += [image_section(_rows(record)), "#### Pós-mortem", posmortem]
    if record.line:
        sections.insert(2, _line_note(record))
    if frozen:
        sections.insert(1, _frozen_note(record.environment))
    return document(
        brand,
        f"Hotfix {record.number} para {record.environment}",
        sections,
        kicker="correção urgente em produção",
        note="aberto automaticamente: não edite os arquivos deste PR à mão",
    )


def _line_note(record: HotfixRecord) -> str:
    commits = ", ".join(f"`{u[:7]}`" for u in record.upstream)
    return (
        f"**Linha de manutenção:** `{cell(record.line)}`. Só leva correções que já estão na main "
        f"({commits}); o que está na main e ainda não foi liberado não vai junto (ADR 0026)."
    )


def line_superseded_comment(brand: Brand, line: str, pr: int) -> str:
    """Comentário no PR urgente anterior da mesma linha."""
    text = f"Fechado por #{pr}, que leva todas as correções pendentes da linha `{cell(line)}`."
    return document(brand, "PR substituído pelo da mesma linha", [alert(Alert.NOTE, text)])


def _frozen_note(env: str) -> str:
    return alert(
        Alert.WARNING,
        f"**{env} está congelado** (`ciclo.entrega.pausar`). O ENV001 barra este PR até "
        "descongelar num PR próprio; depois, atualize a branch deste PR.",
    )


def hotfix_superseded_comment(brand: Brand, number: int, pr: int) -> str:
    """Comentário nos PRs de candidata e de produção fechados pelo hotfix."""
    text = (
        f"Fechado pelo hotfix {number} (#{pr}), que leva uma correção urgente para produção. "
        "A cadeia normal volta sozinha: o próximo merge na main abre uma candidata nova, já "
        "com a correção."
    )
    return document(brand, "PR substituído pelo hotfix", [alert(Alert.NOTE, text)])
