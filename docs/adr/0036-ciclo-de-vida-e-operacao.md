# 0036 — Ciclo de vida e operação do próprio Hermes

**Status.** Aceito (08/12). As partes já em vigor estão marcadas; o resto são os próximos passos.

**Contexto.** Levar o Hermes para a organização põe o Hermes no caminho crítico de todos os
times: o `Hermes CI` é o único check obrigatório (ADR 0006) e o `hermes-org.yml` vale em todos os
repositórios no mesmo instante. Até aqui as versões saíam para 3 sandboxes, com bump manual. Uma
versão ruim, uma regra nova que reprova o que passava ou uma mudança na configuração da org
pararia todos os times de uma vez. Faltava dizer como o Hermes é versionado, como ele mesmo é
entregue e como opera sem derrubar quem depende dele.

**Decisão.**

## 1. O que é versionado

| Peça | Como | Quem depende |
|---|---|---|
| Engine (CLI + `ci.yml` reutilizável) | SemVer na tag `hermes/vX.Y.Z` (**em vigor**) | repositórios, por `engine.ref` e pelo caller |
| Contratos (`hermes.yml` v2, `hermes-org.yml`, `versao` do relatório e das métricas) | número próprio, que só sobe quando quebra compatibilidade | engine, portal e docs |
| Configuração da org (`.github`, `hermes-politicas`) | histórico do git, mudança só por PR com CI | **todos os repositórios, na hora** |
| Portal | SemVer + imagem por digest (ADR 0033) | ninguém no caminho crítico |
| Docs | acompanham a versão menor do engine | pessoas |

## 2. O que cada parte do SemVer promete

- **MAJOR**: muda o `hermes.yml` ou o caller de forma incompatível, **ou faz reprovar algo que
  passava** sem a org ter pedido.
- **MINOR**: recurso novo, ou **regra nova sempre em `warn`**.
- **PATCH**: correção, sem mudança de comportamento esperado.

Regra central: **uma versão do engine nunca deixa um time vermelho sozinha.** Regra nova entra
avisando; virar `block` é decisão da org, registrada no `hermes-org.yml` (como `trunk.modo`,
ADR 0035).

## 3. Ciclo de entrega do Hermes

O Hermes segue o que cobra:

- **Trunk-based no engine**: PRs curtos e `Hermes CI`; a versão é validada no ciclo real do
  anel 0 (**em vigor**; veja os adendos sobre o E2E).
- **Tags imutáveis**: ruleset `hermes-tags` em `hermes/v*` contra apagar, mover e reescrever (**em vigor**). Tags leves, nunca anotadas
  (a v0.38.0 ficou inutilizável por isso).
- **Org sandbox como homologação**: toda versão passa pelos sandboxes (single, monorepo,
  tutorial) e pelo ciclo até prod antes de sair para a org.
- **Compatibilidade testada**: o E2E roda a versão nova contra os `hermes.yml` e
  `hermes-org.yml` de exemplo da versão MAJOR anterior.
- **Changelog por versão**, escrito para dev: o que muda para você e se precisa fazer algo
  (**em vigor**: `CHANGELOG.md`, cobrado pelo guard `changelog`; a tag publica a Release com a
  seção da versão).
- **Suporte**: a MAJOR atual e a anterior, por 6 meses depois da nova. O que vai sair aparece como
  ⚠ no comentário do PR por pelo menos uma MINOR antes de sair.

## 4. Saída em anéis

```
anel 0  sandboxes + repositórios do time Hermes   no dia da tag
anel 1  3 a 5 times voluntários                   +3 dias úteis sem incidente
anel 2  todos                                     +5 dias úteis sem incidente
```

- **Cada repositório fixa a versão exata.** Não há tag móvel (`hermes/v1`): ela mudaria todos os
  times ao mesmo tempo e tiraria do time a chance de ver o vermelho antes.
- **Bump por PR automático**: um robô abre o PR de bump em cada repositório quando o anel dele
  chega. O PR roda o CI do próprio time com a versão nova; o merge é do time (ou automático com
  CI verde, por decisão da org).
- **O anel fica no `hermes-org.yml`** (`hermes.anel` por repositório; padrão 2).
- **Incidente no anel segura os seguintes**: a saída para até a correção (PATCH), que recomeça
  do anel 0.
- **Voltar atrás** é reverter o PR de bump, em lote pelo robô nos repositórios afetados.
  Ninguém espera uma correção para voltar a entregar.

## 5. Configuração da org

O `hermes-org.yml` não passa pelos anéis e vale em todos os repositórios no merge. Por isso:

- **CI no PR do `.github`**: schema, mais a simulação da configuração nova sobre os sandboxes e
  uma amostra de repositórios reais, com o resultado no PR ("estes 12 repositórios ficariam
  vermelhos"). **Em vigor** para os repositórios da org: `hermes org simular` e o workflow
  `org-simular.yml` (o template `org-config-ci.yml.tmpl` vai para o `.github`).
- **Afrouxar** pede um aprovador da org (GOV010, **em vigor**). **Apertar** entra em `warn`, com
  data para virar `block`.
- **Aprovação do time de plataforma**, além da de quem propõe.

## 6. Quando o Hermes é o problema

- **Classe do vermelho** (ADR 0032): `infra` diz "tente de novo; não é seu código" e não culpa o
  dev (**em vigor**).
- **Quebra-vidro**: um time `hermes-emergencia` com bypass no ruleset da branch padrão. Cada uso
  abre uma issue de pós-morte, vale por no máximo 4 horas e aparece no portal e no Teams. É o
  mesmo desenho do hotfix urgente (ADR 0020), para quando o próprio Hermes não responde
  (**em vigor**: `governanca.quebra_vidro`, workflow `hermes-quebra-vidro` à parte do `ci.yml`,
  o único que pede `issues: write`; veja `docs/referencia/quebra-vidro.md`).
- **Dependências de fora**: imagens base e ferramentas do Dagger com espelho interno e fixadas
  por digest; App com PAT de reserva (**em vigor**, desligável por `permitir_pat`).
- **Portal fora do caminho crítico**: fora do ar, as entregas seguem pelos PRs. Ele sai com
  blue/green e checagem de saúde.
- **Operação**:
  - SLO: `Hermes CI` começa em menos de 2 minutos em 99,5% dos PRs, e o veredito falso
    (vermelho que não era do código) fica abaixo de 1%;
  - canal de status no Teams;
  - plantão no time de plataforma.

**Consequências.**

- Times recebem versões novas sem susto: o vermelho novo vem como aviso, e o bump é um PR que eles
  veem passar.
- O time Hermes ganha trabalho fixo: changelog, anéis, robô de bump, simulação da configuração e
  plantão.
- Uma correção urgente demora mais a chegar a todos (até ~8 dias úteis pelos anéis). Para falha
  de segurança, a org pode mandar o PATCH a todos os anéis no mesmo dia.
- A configuração da org vira mudança de alto risco, revisada e simulada como código.

**Próximos passos** (cada um no seu PR):

1. ~~Ruleset nas tags `hermes/*`.~~ Já existia (`hermes-tags`).
2. `hermes.anel` no `hermes-org.yml` e robô de bump que respeita os anéis.
3. CI com simulação no `.github`.
4. ~~Quebra-vidro: time, bypass no ruleset e issue de pós-morte.~~ Feito.
5. E2E de compatibilidade com os exemplos da MAJOR anterior.
6. ~~Changelog por versão~~ (`CHANGELOG.md` e Release por tag) e página "Versões do Hermes" no
   hermes-docs.

## Adendo (08/12/2026): E2E é portão da tag, não do PR

**Contexto.** O E2E rodava em quase todo PR do engine (qualquer mudança em `src/hermes/`) e
levava de 35 a 45 minutos, contra cerca de 2 minutos do `Hermes CI`. Em desenvolvimento, isso
travava o ciclo curto que o trunk-based pede.

**Decisão.**

- No PR, o E2E só roda com a etiqueta `e2e` ou quando o PR muda o que os callers dos times
  executam direto: os workflows reutilizáveis (`ci`, `promote`, `rollback`, `quebra-vidro`) ou
  uma imagem de `images/` (`tools/e2e_scope.py`). O resto é coberto pelo `Hermes CI`.
- O `Hermes CI` continua o único check exigido; o E2E nunca entra nele, então pulado não deixa o
  PR vermelho nem pendente.
- Antes da tag, o E2E é disparado na `main` (Actions → e2e → Run workflow) e precisa ficar verde
  no commit que vira a tag. O workflow `release` confere isso (`tools/e2e_gate.py`): sem E2E verde
  (disparo manual ou agendado) no SHA da tag, a Release não sai.

**Consequências.** O PR do engine fica verde em poucos minutos. Um defeito que só o E2E pega
aparece no agendado da noite ou no disparo antes da tag, não no PR que o causou; quem muda algo
arriscado na entrega põe a etiqueta `e2e` no PR.

## Adendo (09/12/2026): E2E só por disparo manual

**Contexto.** Mesmo só como portão da tag, o E2E levava cerca de 40 minutos a cada versão e
atrasava a entrega das correções.

**Decisão.** O E2E não roda mais em PR, à noite nem antes da tag, e o workflow `release` não
confere E2E. O workflow fica só por disparo manual, para investigar defeitos. A versão nova é
validada no ciclo real dos sandboxes do anel 0 (PR, entrega até prod, migração, rollback)
antes de chegar ao anel 2.

**Consequências.** A tag sai logo depois do merge. Um defeito da entrega aparece no anel 0,
não antes da tag; os anéis (espera do anel 2) seguram o impacto nos times.
