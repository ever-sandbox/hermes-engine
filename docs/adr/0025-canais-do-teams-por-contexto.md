# 0025 — Canais do Teams por contexto (org → repo → target)

**Contexto.** O ADR 0024 manda todos os avisos para um webhook só (`HERMES_TEAMS_WEBHOOK`) e
deixa o repo apenas trocar a lista de eventos. Num monorepo, squads diferentes cuidam de
targets diferentes e querem os avisos no próprio canal. A maior parte das configs do Hermes
muda por contexto: o padrão fica na org e cada repo (e cada parte do monorepo) ajusta.

**Decisão.** Os avisos têm **canais nomeados** e a escolha do canal e dos eventos segue a
herança **org → repo → target/contexto**, campo a campo.

- **URL sempre em secret.** O canal `padrao` é o `HERMES_TEAMS_WEBHOOK` (como antes). Os
  canais nomeados vêm do secret opcional `HERMES_TEAMS_CANAIS`, um JSON
  `{"<canal>": "https://..."}` (de org ou de repo; o do repo vence pela precedência do GitHub).
  Sem `HERMES_TEAMS_WEBHOOK`, um `padrao` no JSON vale como padrão. O YAML só tem nomes
  (minúsculas e hífens): uma URL no YAML é recusada pelo contrato.
- **Mesma forma nos níveis.** `notificacoes.teams` tem `ligado`, `canal` e `eventos` no
  `hermes-org.yml` e no `hermes.yml`; só o `hermes.yml` aceita `targets`, um mapa de
  **ID de target** ou **contexto** para o mesmo trio.
  - Contexto é um prefixo do ID antes de `-`: `loja` vale para `loja-api` e `loja-worker`
    (os subtargets do bounded context `loja`, pelo padrão de monorepo). O ID exato vence o
    contexto; entre contextos, o mais longo.
  - Herança campo a campo: `canal` e `eventos` vêm do nível mais específico que os definiu
    (sem nenhum: canal `padrao`, todos os eventos). `ligado: false` em qualquer nível desliga
    dali para baixo (na org, tudo).
  - Chave de `targets` que não é ID nem contexto de nenhum target descoberto é erro de
    configuração **CFG013** (`hermes validate`/`hermes ci`): renomear um target sem ajustar o
    `hermes.yml` não silencia os avisos do squad.
- **Roteamento.** Cada aviso sabe quais targets toca: promoção, aprovação pendente (pelos
  overlays do PR ou pela candidata), hotfix, rollback, smoke que falhou e release (por
  target). O evento é filtrado na rota de cada target; os targets que sobram são agrupados por
  canal e cada canal recebe **um card só com os seus targets** (versões, botões de release).
  Na falha da `main`, o `hermes status` lê o `hermes-report.json` deste commit: os targets que
  falharam avisam os seus canais; gate do repositório, erro de infraestrutura ou execução sem
  relatório avisam a rota do repositório.
- **Nunca quebra a entrega.** Canal sem webhook vira `⚠ canal X sem webhook em
  HERMES_TEAMS_CANAIS; usando o padrao` (uma vez por execução) e o card vai para o `padrao`,
  se existir. JSON inválido, nome inválido ou valor sem `https://` viram `⚠` sem mostrar o
  valor; os outros canais seguem. Nenhuma URL aparece em log, erro ou `repr`.
- **Workflows.** Os reutilizáveis ganham o secret opcional `teams-canais`, passado por `env:`
  (`HERMES_TEAMS_CANAIS`) só aos passos que já recebiam `teams-webhook` (`hermes promote`,
  `hermes status`, `hermes rollback`); nunca ao passo `hermes ci`, que roda código do PR.
- `hermes notificar teste --canal <canal>` valida um canal; `--target <id>` resolve o canal
  daquele target pelo `hermes.yml` (e pela org) e manda o card para ele.

**Alternativas descartadas.**
- *URL por canal no YAML:* o `hermes.yml` é público dentro da org e fica no histórico; webhook
  do Teams é credencial (quem tem a URL posta no canal).
- *Um secret por canal (`HERMES_TEAMS_<CANAL>`):* o workflow reutilizável teria de declarar cada
  secret de antemão; um JSON num secret só cabe em qualquer número de canais.
- *Canal por arquivo (CODEOWNERS):* dono de código não é quem acompanha a entrega, e o aviso já
  conhece os targets.

**Consequências.**
- Compatível: sem `canal`, sem `targets` e sem `HERMES_TEAMS_CANAIS`, tudo funciona como no
  ADR 0024 (um canal, eventos da org trocados pelo repo).
- Contrato estrito: `canal` no `hermes-org.yml` só depois que **todos** os repos governados
  usarem um engine que conheça o campo (versões antigas recusariam a chave). No `hermes.yml`,
  `canal`/`targets` exigem que o `engine.ref` daquele repo já seja a versão nova.
- Callers antigos (sem `teams-canais`) continuam com o canal `padrao`; para canais nomeados,
  o caller passa `teams-canais: ${{ secrets.HERMES_TEAMS_CANAIS }}` (o `hermes init` já gera).
- O `Detalhe` do card de falha na `main` cita só os jobs, e o `Motivo` do rollback por smoke
  não cita targets: um canal não vê os targets do outro.
- `hermes doctor` avisa quando um caller não repassa os secrets; `hermes setup org` também,
  mas só quando o secret existe na org ou no repo.
