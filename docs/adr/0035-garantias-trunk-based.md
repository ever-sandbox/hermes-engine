# 0035 — Garantias trunk-based e métricas DORA

**Contexto.** O Hermes existe para garantir um SDLC trunk-based. A doc prometia branch curta, PR
pequeno e main sempre liberável, mas o engine só cobrava squash, histórico linear, título
(CMT001) e o `Hermes CI`. Ninguém media se o time estava de fato trabalhando assim.

**Decisão.** Três regras novas no job `politica` (ADR 0032), só em PR para a branch padrão, mais
as métricas que mostram o efeito delas.

| Regra | O que olha | Padrão |
|---|---|---|
| **TBD001** branch longa | dias desde o commit mais antigo do PR (data de autoria: rebase não zera) | 3 dias |
| **TBD002** PR grande | linhas acrescentadas + removidas desde o ancestral comum, sem binários e sem `trunk.ignorar` (padrão: `**/*.lock`, `**/package-lock.json`, `**/pnpm-lock.yaml`, `**/packages.lock.json`, `**/go.sum`, `**/generated/**`; a lista do repo **substitui** a padrão) | 400 linhas |
| **TBD003** main vermelha | o último `Hermes CI` decidido nos 10 commits mais recentes da main falhou, e o título do PR não é `fix`/`revert` | — |

1. **Aviso primeiro.** As três entram em `warn`: aparecem como ⚠ no comentário do PR e não
   reprovam. A org passa a bloquear quando decidir (`trunk.modo: block`, `trunk.main_vermelha:
   block`); `desligado` desliga. O critério sugerido é o relatório dos 30 dias de aviso (item 5):
   com poucos PRs que teriam sido bloqueados, a mudança não trava o time.
2. **Configuração org → repo.** Bloco `trunk` no `hermes-org.yml`, sobrescrito campo a campo no
   `hermes.yml`. Vale o da base do PR (ADR 0003); afrouxar num PR (modo, limites, mais globs em
   `ignorar`) pede um aprovador da org (GOV010, ADR 0030).
3. **Isenções.** Só PRs para a branch padrão são avaliados (PR empilhado sobre outra branch é
   avaliado quando chega à `main`). PRs do próprio Hermes (`hermes/*`: promoção, candidata, rollback) e PRs para as
   linhas `release/*` (ADR 0026) ficam fora das três. Hotfix (`hotfix/*`) fica fora só de TBD001.
4. **Waiver por regra.** `branch-longa`, `pr-grande` e `main-vermelha` no `.hermes/waivers.yml`,
   sem `alvo` (valem para o repositório; com `alvo` não dispensam nada), com dono, justificativa e validade, como os dos gates.
   Exemplo: uma migração grande planejada.
5. **Métricas.** `hermes metricas [--dias 30] [--json] [--saida]` calcula, do git:
   - **lead time**: do merge do PR de código na main até a mudança chegar a produção (a mesma
     leitura da trilha, ADR 0034);
   - **entregas**: commits da main que mudam digest num ambiente de produção, sem contar
     rollbacks e hotfixes (uma por ambiente de produção que mudou);
   - **taxa de falha**: rollbacks e hotfixes de produção sobre as entregas;
   - **MTTR**: da entrega que falhou (a última antes, no mesmo ambiente) até a correção.

   Com token, também a idade das branches (commits do PR), a % do tempo com a main verde e
   quantos PRs entraram com ela vermelha. Junto vai uma **estimativa** do que teria sido
   bloqueado em `block`: com os limites de hoje na janela toda, a main pelo status do commit
   anterior ao merge e sem saber a branch (o squash a perde: hotfix conta em TBD001). O job
   `metricas` do `ci.yml` roda em cada push na branch padrão, em paralelo à entrega e fora do
   veredito, e publica o artefato `hermes-metricas` que o portal mostra.
6. **Main vermelha no Teams.** O aviso de falha na main (ADR 0024) passa a citar o commit e como
   destravar: `git revert <sha>` num PR `revert: ...`, ou um PR `fix: ...`.

**Consequências.**

- O que a doc pedia passa a ter quem cobre, com número e com o que fazer em cada caso.
- O lead time conta a partir do merge, não do primeiro commit: a idade da branch (TBD001) mede
  o trecho de antes. Deploy em produção é a mudança de digest no overlay: o Hermes não sabe quando
  o CD aplicou (a confirmação do ADR 0031, quando ligada, chega depois).
- O job `metricas` faz uma leitura da API por PR e por commit da janela (um repositório com 130
  PRs em 30 dias leva uns 3 minutos), sem atrasar a entrega.
