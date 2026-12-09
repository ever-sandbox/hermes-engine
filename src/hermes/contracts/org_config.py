"""Contrato ``hermes-org.yml``: a configuração da org, num único lugar (repo ``.github``).

Tudo que é específico de uma org (registry, runner, engine, aprovadores, pisos de segurança)
mora aqui. O código do Hermes nunca carrega nome de org fixo.
"""

from datetime import date
from typing import Literal

from pydantic import ConfigDict, Field

from hermes.contracts.common import Approver, EngineRef, RepoSlug, Slug, StrictModel
from hermes.contracts.database_config import DatabaseConfig
from hermes.contracts.rollout import HermesRollout
from hermes.domain.deployments import MAX_MINUTES, DeployPrefs
from hermes.domain.dev_mode import TOTAL_DAYS
from hermes.domain.four_eyes import EyesMode
from hermes.domain.levels import GateMode, SecurityLevel
from hermes.domain.notifications import NoticeEvent, NoticePrefs
from hermes.domain.trunk import TrunkMode, TrunkPrefs

__all__ = [
    "BreakGlass",
    "DeployConfirmation",
    "DevMode",
    "EngineSource",
    "Governance",
    "HermesOrgConfig",
    "HermesRollout",
    "Identity",
    "Notifications",
    "SecurityFloor",
    "TeamsNotifications",
    "TrunkConfig",
    "WaiverPolicy",
]


class EngineSource(StrictModel):
    """De onde o engine é baixado e qual versão é o padrão da org."""

    repo: RepoSlug
    ref: EngineRef


class SecurityFloor(StrictModel):
    """Pisos de segurança: os repositórios podem subir, nunca descer."""

    nivel_minimo: SecurityLevel = SecurityLevel.WOOD
    modo_minimo: GateMode = GateMode.OBSERVE


class WaiverPolicy(StrictModel):
    """Limites para exceções (waivers)."""

    max_dias: int = Field(default=90, ge=1, le=365)
    nunca_dispensaveis: tuple[Slug, ...] = ("secrets", "critical-vuln")


class DevMode(StrictModel):
    """Modo desenvolvimento: temporário, para um projeto avançar com uma pessoa só.

    Permite que o próprio autor aprove promoções de produção pela etiqueta
    ``hermes:aprovado``. Expira sozinho; toda execução mostra o aviso DEV001. Vale na org
    inteira (``governanca.modo_dev``) ou num repo (``modo_dev`` no hermes.yml, ADR 0022).
    """

    autoaprovacao: bool = True
    expira: date = Field(description="Obrigatório. Depois desta data o modo é ignorado.")
    motivo: str = Field(min_length=10, max_length=200)


class BreakGlass(StrictModel):
    """Quebra-vidro (ADR 0036): um time do GitHub que passa por cima do ruleset da branch padrão
    quando o próprio Hermes não responde. Cada uso abre uma issue de pós-mortem."""

    time: Slug = Field(
        description=(
            "Slug do time da org com bypass no ruleset hermes-main (ex.: hermes-emergencia). "
            "Crie o time antes; o hermes setup org só o coloca no ruleset."
        )
    )


class Governance(StrictModel):
    """Proteção aplicada por ``hermes setup org`` aos repositórios listados."""

    repositorios: tuple[str, ...] = Field(
        default=(), description="Repos governados (só o nome). Repos vazios são pulados."
    )
    aprovacoes_minimas: int = Field(default=1, ge=0, le=6)
    code_owners: bool = True
    fila_de_merge: bool = Field(
        default=False,
        description=(
            "Fila de merge no ruleset hermes-main (ADR 0018). Padrão dos repos; cada repo pode "
            "escolher a sua com fila_de_merge no hermes.yml, se fila_de_merge_no_repo deixar."
        ),
    )
    fila_de_merge_no_repo: bool = Field(
        default=True,
        description=(
            "Repos escolhem a própria fila de merge (fila_de_merge no hermes.yml, ADR 0040). "
            "false: vale sempre o fila_de_merge da org."
        ),
    )
    ruleset_org: bool = Field(
        default=True,
        description=(
            "Cria e mantém o ruleset hermes-org na branch padrão do repo .github. false: a org "
            "protege o .github do jeito dela (ruleset de outro nome nunca é tocado). Só adicione "
            "o campo depois que todos os repos usarem um engine que o conheça."
        ),
    )
    modo_dev: DevMode | None = None
    modo_dev_no_repo: bool = Field(
        default=False,
        description="Repos podem ligar o próprio modo desenvolvimento (modo_dev no hermes.yml).",
    )
    modo_dev_total_dias: int = Field(
        default=TOTAL_DAYS,
        ge=1,
        le=730,
        description=(
            "Total acumulado de dias do modo dev de um repositório (ADR 0030): renovar não "
            "reinicia. Só adicione depois que todos os repos usarem um engine que o conheça."
        ),
    )
    permitir_pat: bool = Field(
        default=True,
        description=(
            "Aceita o PAT (HERMES_PAT) quando não há token de App (ADR 0027). false: o engine só "
            "usa token de instalação de App. Só a org decide. Só adicione o campo depois que "
            "todos os repos usarem um engine que o conheça."
        ),
    )
    quatro_olhos: EyesMode = Field(
        default=EyesMode.ESTRITO,
        description=(
            "Quem aprova produção, aceite e hotfix (ADR 0030). estrito: não conta quem pediu, "
            "quem empurrou commit no PR nem quem escreveu o código entregue; cruzado: quem "
            "escreveu conta se cada commit tiver a aprovação de outra pessoa; sem_autoria: "
            "escrever o código não impede; desligado: só o autor do PR não conta. Só adicione "
            "depois que todos os repos usarem um engine que conheça o campo."
        ),
    )
    linhas_de_manutencao: bool = Field(
        default=False,
        description=(
            "Padrão da org para as linhas release/<alvo>/X.Y (ADR 0026); o hermes.yml sobrescreve. "
            "Só adicione depois que todos os repos usarem um engine que conheça o campo."
        ),
    )
    quebra_vidro: BreakGlass | None = Field(
        default=None,
        description=(
            "Time de emergência com bypass no ruleset da branch padrão e auditoria de cada uso "
            "(ADR 0036). Vazio: sem bypass e sem auditoria. Só adicione depois que todos os "
            "repos usarem um engine que conheça o campo."
        ),
    )


class Identity(StrictModel):
    """Como o Hermes se apresenta nos PRs e comentários desta org."""

    nome: str | None = Field(
        default=None,
        min_length=1,
        max_length=60,
        description="Nome da organização exibido no cabeçalho. Vazio usa o nome da org no GitHub.",
    )
    icone: str | None = Field(
        default=None,
        pattern=r"^(https://\S+)?$",
        description=(
            'URL https do ícone (PNG/SVG, quadrado). Ausente usa o ícone do engine; "" tira o '
            "ícone (engine privado ou interno: o GitHub não mostra imagem de repositório privado)."
        ),
    )
    documentacao: str | None = Field(
        default=None,
        pattern=r"^https://\S+$",
        description="URL https da documentação do Hermes para os devs (aparece no rodapé).",
    )


class TeamsNotifications(StrictModel):
    """Avisos no Microsoft Teams (ADR 0024/0025). URL de webhook NUNCA fica aqui: o canal
    ``padrao`` é o secret ``HERMES_TEAMS_WEBHOOK`` e os canais nomeados vêm do secret
    ``HERMES_TEAMS_CANAIS`` (JSON ``{"nome": "https://..."}``); sem eles, nada é enviado."""

    ligado: bool = Field(default=True, description="false desliga os avisos (na org: em todos).")
    canal: Slug | None = Field(
        default=None,
        description=(
            "Nome do canal (chave do secret HERMES_TEAMS_CANAIS ou 'padrao'). Vazio herda; "
            "sem nenhum, 'padrao' (HERMES_TEAMS_WEBHOOK)."
        ),
    )
    eventos: tuple[NoticeEvent, ...] | None = Field(
        default=None,
        description=(
            "Eventos avisados. Vazio (omitido) herda: no repo, a lista da org; na org, todos."
        ),
    )

    def prefs(self) -> NoticePrefs:
        """Preferência no formato do domínio."""
        return NoticePrefs(self.ligado, self.eventos, self.canal)


class DeployConfirmation(StrictModel):
    """Confirmação da implantação pelo GitHub Deployments (ADR 0031). Vazio herda: org, depois
    ``ciclo.implantacao`` do ``hermes.yml``, depois o ambiente; sem nenhum, desligada."""

    confirmar: bool | None = Field(
        default=None,
        description=(
            "Antes do smoke, da próxima promoção e da Release, espera o CD postar um GitHub "
            "Deployment 'success' do commit (environment = nome do ambiente, ou "
            "<ambiente>/<target>). Padrão: false."
        ),
    )
    prazo_minutos: int | None = Field(
        default=None,
        ge=1,
        le=MAX_MINUTES,
        description=(
            "Minutos, contados do merge, para a confirmação chegar. Esgotado: DPL001, nada segue "
            "(sem rollback automático). Padrão: 15."
        ),
    )

    def prefs(self) -> DeployPrefs:
        """Preferência no formato do domínio."""
        return DeployPrefs(self.confirmar, self.prazo_minutos)


class TrunkConfig(StrictModel):
    """Garantias trunk-based (ADR 0035). Vazio herda: org, depois o ``hermes.yml``; sem nenhum,
    os padrões abaixo, em ``warn``."""

    modo: TrunkMode | None = Field(
        default=None,
        description=(
            "TBD001 (branch longa) e TBD002 (PR grande): warn avisa, block reprova, desligado "
            "não avalia. Padrão: warn."
        ),
    )
    branch_idade_max_dias: int | None = Field(
        default=None, ge=1, le=60, description="TBD001: dias desde o commit mais antigo. Padrão: 3."
    )
    pr_linhas_max: int | None = Field(
        default=None,
        ge=50,
        le=10_000,
        description="TBD002: linhas acrescentadas + removidas. Padrão: 400.",
    )
    ignorar: tuple[str, ...] | None = Field(
        default=None,
        description=(
            "Globs que não contam no tamanho do PR (** atravessa pastas). Substitui a lista "
            "padrão (lockfiles e **/generated/**)."
        ),
    )
    main_vermelha: TrunkMode | None = Field(
        default=None,
        description="TBD003: PR que não é fix/revert com a main vermelha. Padrão: warn.",
    )

    def prefs(self) -> TrunkPrefs:
        """Preferência no formato do domínio."""
        return TrunkPrefs(
            self.modo,
            self.branch_idade_max_dias,
            self.pr_linhas_max,
            self.ignorar,
            self.main_vermelha,
        )


class Notifications(StrictModel):
    """Canais de notificação do Hermes."""

    teams: TeamsNotifications = TeamsNotifications()


class HermesOrgConfig(StrictModel):
    """Raiz do ``hermes-org.yml``."""

    model_config = ConfigDict(title="hermes-org.yml v1")

    version: Literal[1]
    engine: EngineSource
    registry: str = Field(
        pattern=r"^[a-z0-9.-]+(:[0-9]+)?(/[a-z0-9._-]+)+$",
        description=(
            "Raiz das imagens, ex.: ghcr.io/<org>. A imagem de cada target é "
            "<registry>/<repositório>/<target> (ADR 0039)."
        ),
    )
    runner: str = Field(default="ubuntu-latest", min_length=1)
    aprovadores_padrao: tuple[Approver, ...] = Field(min_length=1)
    administradores: tuple[Approver, ...] = Field(
        default=(),
        description=(
            "Admins do Hermes: veem as políticas da organização no portal (usuários ou org*time)"
        ),
    )
    seguranca: SecurityFloor = SecurityFloor()
    waivers: WaiverPolicy = WaiverPolicy()
    governanca: Governance = Governance()
    identidade: Identity = Identity()
    notificacoes: Notifications = Field(
        default=Notifications(),
        description=(
            "Avisos no Teams (ADR 0024/0025). Só adicione (ou use 'canal') depois que todos os "
            "repos usarem um engine que conheça o campo (contrato estrito)."
        ),
    )
    trunk: TrunkConfig = Field(
        default=TrunkConfig(),
        description=(
            "Padrão da org para as garantias trunk-based (ADR 0035); o hermes.yml sobrescreve. "
            "Só adicione depois que todos os repos usarem um engine que conheça o campo."
        ),
    )
    implantacao: DeployConfirmation = Field(
        default=DeployConfirmation(),
        description=(
            "Padrão da org para a confirmação da implantação (ADR 0031); o hermes.yml sobrescreve. "
            "Só adicione depois que todos os repos usarem um engine que conheça o campo."
        ),
    )
    banco: DatabaseConfig = Field(
        default=DatabaseConfig(),
        description=(
            "Padrão da org para as migrações de banco (ADR 0037); o hermes.yml sobrescreve. "
            "Só adicione depois que todos os repos usarem um engine que conheça o campo."
        ),
    )
    hermes: HermesRollout = Field(
        default=HermesRollout(),
        description=(
            "Saída em anéis do próprio engine (ADR 0036): o hermes bump abre o PR de bump em cada "
            "repositório quando o anel dele chega. Só adicione depois que todos os repos usarem "
            "um engine que conheça o campo (contrato estrito)."
        ),
    )
