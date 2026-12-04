# 0030 — Quem pode aprovar: quatro olhos e ciclo protegido pela org

**Contexto.** "O autor do PR não conta" perde o sentido quando quem abre o PR é a automação (PAT ou
App). E a lista de aprovadores fica no `hermes.yml`, que muda por um PR comum do próprio
repositório.

**Decisão 1: quatro olhos.** Em produção (PRD001), aceite da candidata (ACE001) e hotfix (HOT006),
além do autor do PR, não conta a aprovação de quem:

| Quem | De onde vem |
|---|---|
| pediu a promoção ou o rollback à mão | rodapé `Pedido-por` que o Hermes grava no commit (`GITHUB_ACTOR` do dispatch e de quem reexecutou); o pedido da candidata vale também para o PR de produção dela |
| empurrou commit na branch do PR | atividade do repositório, autenticada pelo GitHub, e autores dos commits do PR |
| escreveu o código entregue | autores, coautores e autor do PR de cada commit do target entre o digest atual de produção e o novo (`hermes-origem.yaml`) |

- A aprovação vale para o commit **head**: aprovação de commit anterior não conta.
- **Quem mergeia não é autor nem solicitante.** Num squad pequeno, quem faz o merge aprova.
- O commit novo vem da origem que a base registra para o digest **e** da que o PR traz. Sem origem,
  conta tudo até a ponta da base; sem produção anterior, todo o histórico do target.
- Rollback não tem código novo: só contam o pedido e os pushes.
- Aceite que já está na base não é recalculado (o intervalo mudou desde então); aceite novo é.
- API incompleta é erro (código 4), nunca "ninguém participou".
- Modo dev válido (da org ou do repo) suspende a regra: a autoaprovação continua.

Configurável só na org, `governanca.quatro_olhos`:

| Valor | Efeito |
|---|---|
| `estrito` (padrão) | tudo acima |
| `cruzado` | quem escreveu código conta se **cada** commit entregue tiver a aprovação de alguém que não o escreveu: duas pessoas que se revisam bastam |
| `sem_autoria` | escrever o código não impede; pedir e empurrar, sim |
| `desligado` | só o autor do PR não conta (a aprovação ainda vale só para o head) |

**Decisão 2: afrouxar o ciclo pede a org (GOV010).** Um PR que afrouxa o `hermes.yml` espera, nele
mesmo, a aprovação de alguém de `aprovadores_padrao` (não o autor nem quem empurrou commit):

- ambiente removido, que deixa de ser produção ou que sai do caminho até ela; `pausar` removido;
- `aprovadores`, `aceite`, `declarantes` ou aprovadores de hotfix **ampliados** (tirar pessoas é
  livre; vazio conta como o padrão da org);
- hotfix ou linhas de manutenção ligados, pós-mortem mais longo, incidente dispensado;
- `smoke` desligado, check de `alvos.smoke` removido (de target que ainda existe) ou sem `contem`;
- confirmação da implantação desligada num ambiente que a tinha (ADR 0031);
- `modo_dev` ligado ou renovado.

Endurecer não pede nada. Só o modo dev **da org** permite a autoaprovação aqui (com a etiqueta): o
do repositório não aprova a própria renovação. A adoção (base sem `hermes.yml`) fica de fora: o
`hermes init` segue criando o projeto em modo dev, se a org permitir.

**Decisão 3: total acumulado do modo dev do repositório.** O prazo de 90 dias vale por declaração.
O total é somado do histórico do `hermes.yml` na branch padrão: ligar, desligar e renovar não o
reinicia, e o dia conta inteiro. Passou de `governanca.modo_dev_total_dias` (padrão 180), o modo é
ignorado (DEV005) e o `setup org` volta a exigir as aprovações. Só a org estende.

**O que muda ao atualizar.**
- Fora do modo dev, quem escreveu o código deixa de poder aprovar a entrega. Equipe em que todos
  escrevem: `cruzado`, ou um aprovador de fora (liderança, outro squad, plataforma).
- Na **primeira** ida a produção conta todo o histórico: comece em modo dev ou tenha um aprovador de
  fora.
- O aprovador não deve usar "Update branch" nem editar a branch do PR que vai aprovar: conta como
  push. Com a fila de merge, não é preciso.
- Pedir a promoção à mão tira a pessoa da aprovação daquela entrega.
- Os campos novos da org só entram depois que todos os repos usarem esta versão (contrato estrito).
- Aprovador por time continua dependendo da App Leitura (ADR 0027); sem ela, APR001 avisa.

**Limites.** O PAT é de uma pessoa: PR e pushes da automação são dela, que nunca aprova. Com a App,
a automação não é ninguém. Coautor só é reconhecido se o e-mail estiver ligado a uma conta.
