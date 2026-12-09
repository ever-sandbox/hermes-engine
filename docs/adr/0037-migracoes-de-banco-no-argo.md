# 0037 — Migrações de banco (Liquibase) rodadas pelo Argo CD

**Status.** Aceito (08/12).

**Contexto.** Os times rodam o Liquibase à mão antes de cada implantação. O monorepo já tem o
padrão: `infra/database/liquibase/<target>/`, uma pasta por target. Três restrições mudam o
desenho:

- **o cluster pode não alcançar o GitHub**, e o Actions não alcança o cluster: nada pode ser
  empurrado do Actions para o banco;
- **o Argo CD é o único CD** e é por ele que o Hermes sempre se integra (ADR 0031);
- **o banco pode ser só do target ou compartilhado** entre vários, e isso não é previsível.

**Decisão.** O Hermes empacota as migrações como imagem, o PR de promoção leva essa imagem junto
com a da aplicação, e o **Argo CD roda um Job antes da aplicação subir** (hook `PreSync`).
O Actions só valida e constrói; quem toca no banco é o cluster.

```
PR (Actions)                       promoção (PR de overlay)              cluster (só Argo CD)
valida changelog (DB001…)  build   imagem app   @sha256:…      Argo CD   PreSync Job: liquibase update
SQL gerado no comentário  ──────▶  imagem banco @sha256:…     ───────▶  ok → rollout da aplicação
                                   (mesmo PR, mesma versão)              falhou → sync para, versão antiga segue
```

## 1. Imagens

- **`hermes-liquibase`**, publicada pelo Hermes e versionada com o engine (ADR 0036): Liquibase,
  drivers JDBC e um wrapper que faz `validate`, `tag <versão>`, `update` e imprime um resumo
  legível (changeSets aplicados, tempo, o que falhou).
- **Imagem de migração por target**: `FROM hermes-liquibase` mais a pasta do target. Construída
  no mesmo run da aplicação, assinada como ela (ADR 0011) e promovida por digest. É
  **build-once**: o SQL que roda em prod é o que rodou em dev e homolog.
- **Mesmo caminho do repositório dentro da imagem.** A pasta é copiada para
  `/workspace/infra/database/liquibase/<target>/` e o Liquibase roda com `/workspace` como raiz
  de busca. O Liquibase identifica um changeSet por `id` + `author` + caminho do arquivo: com o
  caminho igual ao que os times usam hoje à mão, o histórico que já está no banco é reconhecido, e
  nada roda de novo.
- **Registry alcançável pelo cluster**: o mesmo de onde ele já puxa as imagens das aplicações
  (espelho interno, se o GHCR não for alcançável).

## 2. No cluster

- **Componente Kustomize do Hermes** (`components/liquibase`) que o overlay do target inclui. Ele
  traz o Job `<target>-banco` com:
  - `argocd.argoproj.io/hook: PreSync` e `hook-delete-policy: BeforeHookCreation`: roda uma vez
    por sincronização, antes de qualquer recurso da aplicação;
  - `backoffLimit: 0` e `activeDeadlineSeconds` (padrão 15 min): falha não fica tentando sozinha.
    A Application do Argo CD precisa de `syncPolicy.retry.limit: 0`: o Argo CD 3 tenta a
    sincronização 5 vezes por padrão, o que rodaria a migração falha 5 vezes;
  - credencial de um Secret do cluster (`<target>-banco`, ou o que o External Secrets/Vault
    entregar). **A credencial nunca passa pelo Actions nem pelo git**, e é de um usuário de
    migração (com DDL), separado do usuário da aplicação;
  - `--contexts` do ambiente (`dev`, `homolog`, `prod`, mapeáveis no `hermes.yml`).
- **Falhou = nada muda.** O hook falho interrompe a sincronização: a aplicação nova não sobe, a
  antiga continua atendendo, e o Argo mostra o Job vermelho com o log.
- **Mas a falha volta a cada commit.** O `retry.limit: 0` vale para a mesma revisão. Com a
  Application `OutOfSync`, cada commit novo na `main` é outra revisão: o `automated` sincroniza
  de novo e o PreSync falho segura a Application até o prazo do Job (15 min) outra vez (visto no
  ensaio de 08/12). Mitigação: corrigir para a frente ou reverter logo, e um
  `activeDeadlineSeconds` menor em dev.
- **Um marcador acompanhado** (nota de 09/12, visto no ensaio). Hook não entra na comparação do
  Argo CD: uma promoção que só troca o digest de `<target>-banco` (aplicação igual, por exemplo
  num revert com a imagem do cache) e o PR que inclui o componente deixavam a Application
  `Synced`, sem rodar a migração. O componente traz um `PodTemplate` inerte
  `<target>-banco-versao` com a imagem de migração: o `images:` do overlay grava nele o mesmo
  digest dos Jobs, e digest novo (ou o marcador novo) deixa a Application `OutOfSync`. Sem
  reiniciar a aplicação (uma anotação no pod template do Deployment forçaria um rollout) e sem
  mudar o engine: promoção, candidata, hotfix e rollback já regravam o digest. Cópia antiga do
  componente, sem o marcador, recebe o aviso DB007 no render de produção.
- **Antes e depois.** ChangeSets com o label `pos` rodam num segundo Job, `PostSync`, depois que
  a aplicação nova está saudável: cargas de dados longas e a fase *contract* (item 4). O Job
  `PreSync` roda com `--label-filter='!pos'`, o `PostSync` com `--label-filter=pos`.

**Por que Job e não init container.** O init container roda em cada pod: 3 réplicas são 3
execuções, e cada reinício ou aumento de réplicas roda de novo. Uma falha vira CrashLoop com o
rollout pela metade, e o log fica espalhado. O Job do hook roda uma vez por implantação, segura a
aplicação antiga quando falha e deixa um registro por versão.

## 3. Banco do target ou compartilhado

O mesmo desenho serve aos dois casos, sem o Hermes precisar saber qual é:

- **Uma tabela de histórico para todos** (`DATABASECHANGELOG`, a padrão, a que os times já usam).
  Os changeSets de targets diferentes não se confundem porque o caminho do arquivo tem o target.
- **Uma trava para todos** (`DATABASECHANGELOGLOCK`): dois targets do mesmo banco que sincronizam
  juntos rodam um depois do outro, nunca ao mesmo tempo.
- **Cada target é dono dos seus objetos.** Num banco compartilhado, um target não altera tabela de
  outro. Quando um depende do outro, a mudança vai em duas etapas (item 4), e a ordem das
  promoções resolve.

## 4. Regra que torna seguro: expandir e contrair

A migração roda **antes** da versão nova, e voltar a aplicação **não desfaz o banco**. Por isso,
toda migração do `PreSync` precisa funcionar com a versão que está rodando:

- **expandir** (criar coluna, tabela, índice) vai na versão N;
- **contrair** (apagar o que a versão anterior lia) vai na N+1 ou depois, com o label `pos`.

Rollback de banco nunca é automático: é um comando explícito
(`rollback-to-tag <versão a desfazer>`: o wrapper marca a tag **antes** do `update`, então ela
aponta para o estado anterior àquela versão) num PR de hotfix (ADR 0020).

## 5. Regras no PR

Rodam no job `politica` (ADR 0032), sem banco nem cluster. Entram em `warn` e viram `block` por
decisão da org, como as TBD (ADR 0035):

| Regra | O que olha |
|---|---|
| **DB001** changeSet alterado | um changeSet que já está na `main` mudou de conteúdo (mudaria o checksum e quebraria a implantação) |
| **DB002** sem rollback | changeSet sem `rollback` (as mudanças que o Liquibase desfaz sozinho ficam de fora) |
| **DB003** destrutivo | `dropTable`, `dropColumn`, `modifyDataType`, `sql` com `DROP`/`TRUNCATE` fora do label `pos`: pede um aprovador do time de banco (CODEOWNERS em `infra/database/` mais GOV) |
| **DB004** fora da pasta | changeSet do target que inclui arquivo de outra pasta de target |

O comentário do PR mostra o SQL que vai rodar (`updateSQL` contra um banco vazio da mesma
família, em container), para quem revisa ver o comando de verdade.

## 6. Configuração (padrão org → repo → target)

```yaml
banco:
  ferramenta: liquibase
  modo: aplicar            # aplicar | plano | desligado
  timeout_min: 15
  contextos: {dev: dev, homolog: hml, prod: prd}
  alvos:
    loja-api:
      changelog: infra/database/liquibase/loja-api/changelog-master.xml   # padrão
      segredo: loja-api-banco
```

Target com a pasta `infra/database/liquibase/<target>/` entra sozinho. `modo: plano` roda no
cluster só o `updateSQL` e mostra no log o que **rodaria**, sem tocar no banco.

## 7. Adoção sem susto

O banco já tem o histórico das execuções à mão. Cada target entra assim:

1. `modo: plano` em dev. O log do Job precisa listar só os changeSets novos. Se listar o que já
   foi aplicado, o caminho dos arquivos não bate com o histórico: corrige antes de ligar.
2. `modo: aplicar` em dev, depois em homolog e prod pela promoção normal.
3. As regras DB001 a DB004 em `warn` por 30 dias, com o relatório do que teriam bloqueado.

## 8. Retorno sem o cluster falar com o GitHub

- **O Argo CD é a fonte da verdade da implantação**: o Job do banco aparece na árvore da aplicação,
  com estado e log.
- **Argo CD Notifications para o Teams**, se a rede do cluster alcançar o Teams: "banco de
  loja-api em prod: 3 changeSets aplicados" ou "falhou no changeSet X, aplicação não subiu".
- **Confirmação no Hermes** (ADR 0031) só com um caminho de volta: um relay de saída ou um runner
  dentro da rede que leia a API do Argo. Sem ele, `implantacao.confirmar` fica desligado e a trilha
  do PR mostra "aplicado no git; implantação não confirmada pelo cluster". O próprio Liquibase
  guarda, na tabela `DATABASECHANGELOG`, o que rodou, quando e com qual tag de versão.

**Premissa a confirmar.** O Argo CD lê o repositório (direto ou por um espelho do git) e o cluster
puxa imagens de um registry alcançável. Sem isso, nem a aplicação implanta hoje.

**Consequências.**

- Ninguém roda migração à mão: o banco muda pela mesma promoção, aprovação e trilha da aplicação.
- O SQL de prod é revisado no PR e é o mesmo que passou por dev e homolog.
- Os times passam a escrever migrações compatíveis com a versão anterior (expandir e contrair).
  Isso é a parte que mais muda o hábito, e a doc precisa de exemplos.
- O Hermes ganha uma imagem a manter (`hermes-liquibase`, com drivers) e um componente Kustomize.
- Sem caminho de volta do cluster, o Hermes não sabe se a migração rodou; o Argo e o Teams sabem.

**Próximos passos.**

1. Imagem `hermes-liquibase` e o wrapper (resumo, `modo: plano`).
2. Build da imagem de migração por target no job de build, assinatura e promoção por digest.
3. Componente Kustomize `components/liquibase` (PreSync, PostSync `pos`) e exemplo no
   `examples/cluster-local`, com um Postgres no kind.
4. Regras DB001 a DB004 e o SQL no comentário.
5. Bloco `banco` nos schemas e na doc (página "Migrações de banco", com expandir e contrair).
6. Ensaio no sandbox: target com banco próprio e dois targets num banco compartilhado.
