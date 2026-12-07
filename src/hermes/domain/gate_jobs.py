"""Um job por gate (ADR 0032): quais jobs do ``ci.yml`` rodam e como cada um se chama.

O job ``politica`` decide a lista; cada job de gate roda só se o seu nome estiver nela. A lista
viaja como texto ``,secrets,sast,`` (vírgulas nas pontas), para o ``contains()`` do workflow
nunca confundir um gate com outro.
"""

from collections.abc import Iterable, Mapping

from hermes.domain.levels import Enforcement, Gate

__all__ = [
    "GATE_LABEL",
    "JOB_GATES",
    "POLICY_JOB",
    "gate_list",
    "jobs_to_run",
    "parse_gate_list",
]

POLICY_JOB = "politica"
"""Avalia regras, plano e versões; nunca roda contêiner de gate."""

JOB_GATES: tuple[Gate, ...] = (
    Gate.SECRETS,
    Gate.SAST,
    Gate.VULNERABILITY,
    Gate.SCA,
    Gate.SBOM,
    Gate.TEST,
    Gate.SIGNATURE,
    Gate.BUILD,
)
"""Gates que o engine executa, cada um no seu job. A ordem é a do relatório."""

GATE_LABEL: Mapping[Gate, str] = {
    Gate.COMPLIANCE: "Política",
    Gate.SECRETS: "Segredos",
    Gate.SAST: "Análise estática (SAST)",
    Gate.VULNERABILITY: "Vulnerabilidades",
    Gate.SCA: "Licenças (SCA)",
    Gate.SBOM: "SBOM",
    Gate.TEST: "Build e testes",
    Gate.SIGNATURE: "Assinatura",
    Gate.BUILD: "Build da imagem",
    Gate.DAST: "DAST",
}
"""Nome que o dev lê no job, no comentário e no status."""


def jobs_to_run(enforcement: Mapping[Gate, Enforcement], publishes: bool) -> tuple[Gate, ...]:
    """Gates com job nesta execução. Gate desligado não tem job.

    O ``build`` roda também desligado quando o evento publica: é ele que constrói e envia a
    imagem que a entrega promove.
    """
    return tuple(
        g
        for g in JOB_GATES
        if enforcement.get(g, Enforcement.OFF) is not Enforcement.OFF
        or (g is Gate.BUILD and publishes)
    )


def gate_list(gates: Iterable[Gate]) -> str:
    """``,secrets,test,`` (ou ``,`` sem nenhum)."""
    return "," + "".join(f"{g.value}," for g in gates)


def parse_gate_list(text: str) -> tuple[Gate, ...]:
    """Inverso de :func:`gate_list`; nome desconhecido é erro (lista adulterada)."""
    names = [n.strip() for n in text.split(",") if n.strip()]
    known = {g.value: g for g in JOB_GATES}
    unknown = [n for n in names if n not in known]
    if unknown:
        msg = f"gate(s) desconhecido(s) na lista: {', '.join(unknown)}"
        raise ValueError(msg)
    return tuple(known[n] for n in names)
