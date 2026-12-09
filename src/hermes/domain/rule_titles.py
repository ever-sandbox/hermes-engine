"""Nome curto de cada regra, para o dev ler ``TBD001 · branch longa`` em vez de só o ID.

O catálogo completo (quando vale, se é dispensável) está em ``docs/referencia/regras.md``; a
documentação da org tem uma âncora por regra, o ID em minúsculas (``#tbd001``).
"""

from collections.abc import Mapping

__all__ = ["RULES_PAGE", "RULE_TITLE", "rule_label", "rule_url"]

RULES_PAGE = "referencia/regras/"
"""Página do catálogo de regras, relativa à raiz da documentação."""

RULE_TITLE: Mapping[str, str] = {
    # Configuração
    "CFG001": "contrato inválido",
    "CFG002": "hermes.yml ausente",
    "CFG010": "overlay não renderiza",
    "CFG011": "imagem sem digest",
    "CFG012": "target sem base do Kustomize",
    "CFG013": "canal do Teams sem target",
    "CFG014": "smoke sem nada a testar",
    "CFG015": "overlay que não dá para conferir",
    # Política e governança
    "POL001": "segurança abaixo do piso da org",
    "CMT001": "título fora do padrão",
    "GOV001": "primeiro hermes.yml",
    "GOV002": "repositório fora da governança",
    "GOV008": "waiver junto com outras mudanças",
    "GOV009": "segurança afrouxada",
    "GOV010": "ciclo afrouxado sem a org",
    "WAI001": "waiver expirado",
    "WAI002": "waiver longo demais",
    "WAI003": "regra que não pode ser dispensada",
    "WAI004": "waiver com data no futuro",
    "APR001": "time aprovador ilegível",
    # Trunk-based
    "TBD001": "branch longa",
    "TBD002": "PR grande",
    "TBD003": "main vermelha",
    # Banco de dados
    "DB001": "changeSet alterado",
    "DB002": "changeSet sem rollback",
    "DB003": "mudança destrutiva",
    "DB004": "changelog fora da pasta",
    "DB005": "changelog ilegível",
    "DB006": "migrações sem imagem",
    "DB007": "migração sem marcador",
    # Entrega e produção
    "ACE001": "aceite pendente",
    "REL001": "liberação alterada",
    "REL002": "produção sem candidata",
    "REL003": "versão já liberada",
    "PRD001": "aprovação de produção pendente",
    "ENV001": "ambiente congelado",
    "DPL001": "implantação não confirmada",
    # Quarentena
    "QUA001": "digest em quarentena",
    "QUA002": "liberação de quarentena inválida",
    "QUA003": "liberação de quarentena sem aprovação",
    # Gates
    "TST001": "build ou testes falharam",
    "BLD001": "build da imagem falhou",
    "SEC001": "segredo no código",
    "SAS001": "análise estática",
    "VUL001": "dependência vulnerável",
    "SCA001": "licença proibida",
    "SBM001": "SBOM não gerado",
    "SIG001": "imagem sem assinatura",
    "SIG002": "digest sem assinatura",
    "CAC001": "imagem reconstruída",
    "INF001": "falha de infraestrutura",
    # Hotfix
    "HOT001": "hotfix desligado",
    "HOT002": "quem não pode declarar hotfix",
    "HOT003": "hotfix sem incidente",
    "HOT004": "hotfix que não é correção",
    "HOT005": "pós-mortem vencido",
    "HOT006": "aprovação do hotfix pendente",
    "HOT007": "registro de hotfix alterado",
    "HOT008": "PR urgente diferente do esperado",
    "HOT009": "hotfix sem efeito",
    # Linha de manutenção
    "LIN001": "linha de manutenção inválida",
    "LIN002": "linha fora da série",
    "LIN003": "mudança que não é PATCH",
    "LIN004": "cherry-pick sem origem",
    "LIN005": "arquivo fora do target da linha",
    "LIN006": "configuração diferente da main",
    "LIN007": "linha menos protegida que a main",
    "LIN008": "produção rebaixada",
    "LIN009": "linhas sem efeito",
    "LIN010": "cherry-pick adaptado",
    # Engine e modo desenvolvimento
    "ENG001": "gates ainda não executados",
    "DEV001": "modo desenvolvimento ativo",
    "DEV002": "modo desenvolvimento expirado",
    "DEV003": "modo desenvolvimento longo demais",
    "DEV004": "modo desenvolvimento não permitido",
    "DEV005": "modo desenvolvimento esgotado",
}
"""ID -> nome curto, em minúsculas (vai depois do ID: ``TBD001 · branch longa``)."""


def rule_label(rule_id: str) -> str:
    """``TBD001 · branch longa`` (só o ID, se a regra não tiver nome)."""
    title = RULE_TITLE.get(rule_id)
    return f"{rule_id} · {title}" if title else rule_id


def rule_url(rule_id: str, docs: str | None) -> str | None:
    """Link da regra no catálogo da documentação; ``None`` sem documentação configurada."""
    if not docs:
        return None
    return f"{docs.rstrip('/')}/{RULES_PAGE}#{rule_id.lower()}"
