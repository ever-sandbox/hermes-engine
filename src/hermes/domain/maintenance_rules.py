"""Regras da linha de manutenção (ADR 0026). Classe POLICY, nunca dispensáveis.

- LIN001: branch ``release/`` que não é uma linha válida (nome, alvo ou função incompleta).
- LIN002: linha que não nasceu de uma tag liberada da série ou tem histórico inesperado.
- LIN003: mudança que não é só PATCH.
- LIN004: sem upstream verificável na main (upstream first).
- LIN005: arquivo fora do alvo da linha ou além do que o upstream mudou.
- LIN006: governança da linha (ou versão do engine) diferente da main.
- LIN007: linha sem proteção, ou com menos proteção que a main.
- LIN008: entrega que rebaixaria a produção, perderia uma correção da linha ou repetiria versão.
- LIN009 (aviso de config): linhas ligadas, mas algo falta para funcionarem.
- LIN010 (aviso): cherry-pick adaptado, diferente do commit da main.
"""

from dataclasses import dataclass

from hermes.domain.findings import Finding, FindingClass, Severity

__all__ = ["Problem", "adapted_finding", "config_finding", "line_finding"]

_FIX = {
    "LIN001": "Use release/<alvo>/X.Y (ou release/X.Y para o target na raiz), com hotfix ligado na "
    "main (ciclo.hotfix, canal hotfix_pr e ambiente de produção).",
    "LIN002": "Recrie a linha a partir da tag: git push origin "
    "'<alvo>/vX.Y.Z^{commit}:refs/heads/release/<alvo>/X.Y'.",
    "LIN003": "A linha só aceita correção: título 'fix(<alvo>): ...', sem '!', BREAKING CHANGE, "
    "feat ou rodapé Versao: minor/major. O resto vai pela main.",
    "LIN004": "Mergeie a correção na main primeiro, traga com git cherry-pick -x e coloque no "
    "corpo do PR a linha '(cherry picked from commit <sha>)'.",
    "LIN005": "Deixe no PR só os arquivos do target (e das bibliotecas dele) que a correção mudou "
    "na main.",
    "LIN006": "No mesmo PR, iguale a governança à da main: git checkout origin/main -- hermes.yml "
    ".github .hermes/waivers.yml (e CODEOWNERS).",
    "LIN007": "Peça à plataforma para rodar hermes setup org --apply (ruleset hermes-linhas).",
    "LIN008": "Entregue pela main (candidata) ou corrija na linha da versão que está em produção.",
}


@dataclass(frozen=True)
class Problem:
    """Motivo de recusa: regra, o que houve e onde."""

    rule: str
    message: str
    location: str = "linha de manutenção"


def line_finding(problem: Problem, block: bool = True) -> Finding:
    """Achado LIN00x a partir do problema."""
    return Finding(
        problem.rule,
        Severity.BLOCK if block else Severity.WARN,
        FindingClass.POLICY,
        problem.message,
        _FIX[problem.rule],
        problem.location,
        False,
    )


def adapted_finding(location: str) -> Finding:
    """LIN010: o diff do PR difere do commit da main (conflito resolvido à mão)."""
    return Finding(
        "LIN010",
        Severity.WARN,
        FindingClass.POLICY,
        "o cherry-pick foi adaptado: o diff não é igual ao do commit da main.",
        "Revise as diferenças com atenção; deixe só o necessário para a correção na linha.",
        location,
        False,
    )


def config_finding(missing: str) -> Finding:
    """LIN009: linhas ligadas no ``hermes.yml``, mas falta algo."""
    return Finding(
        "LIN009",
        Severity.WARN,
        FindingClass.CONFIG,
        f"ciclo.linhas_de_manutencao está ligado, mas falta {missing}.",
        "Complete a configuração ou desligue ciclo.linhas_de_manutencao.",
        "hermes.yml",
        False,
    )
