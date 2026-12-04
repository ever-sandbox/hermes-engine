# 0006 — "Hermes CI" como commit status publicado pelo engine

**Contexto.** Num workflow reutilizável, o check aparece como `<job do caller> / <job>` e o
nome muda de repo para repo. Além disso, um job pulado conta como aprovado para um required
check, e o ruleset casa o check pelo nome exato.

**Decisão.** O job final do `ci.yml` reutilizável roda sempre (`if: always()`) e publica o
commit status com contexto exatamente `Hermes CI`, via `hermes status`. Ele é `success` só se
todos os jobs exigidos terminaram com `success`. No próprio engine, o job agregador se chama
`Hermes CI`. O ruleset exige esse contexto em todo repo governado.

**Consequências.** O nome é o mesmo em todo repo. Se o status nunca é publicado, o merge fica
bloqueado (falha fechada). Os checks por alvo continuam como commit statuses até a GitHub App
chegar.

**Atualização: só a avaliação contra a branch padrão publica.** O status é por commit, e um mesmo
commit pode ser head de PRs para bases diferentes. `Hermes CI` só é publicado quando o evento é
avaliado contra a branch padrão (base do PR, base da fila de merge, push) ou contra uma linha de
manutenção ligada (ADR 0026). PR para outra branch (empilhado, por exemplo) roda os gates e mostra
o resultado no job e no comentário, mas não publica o status; ao trocar a base para a padrão, o
evento `edited` reavalia. Com as linhas desligadas, `release/**` é outra branch qualquer.

O caller também escuta `unlabeled` e as revisões `edited` e `dismissed`: aprovação retirada
reavalia o PR. Repositórios já adotados precisam copiar o bloco `on:` do caller novo
(`hermes init` não sobrescreve); sem isso, tudo funciona como antes.

**Atualização: reexecução de um run antigo.** O "Re-run" repete o payload e o commit de merge da época.
O `hermes ci` relê o PR pela API: título, corpo e autor são os de agora, e a base é a do merge avaliado.
- Evento de outro commit, ou de um PR que mudou de base, é recusado (código 2): vale a execução nova. O
  comentário do PR não é trocado pelo de um commit antigo.
- Numa reexecução, se o `hermes.yml` ou o `.hermes/waivers.yml` da base mudou desde o evento, também:
  atualize a branch do PR ou feche e reabra.
- PR que não pode ser lido é erro de infraestrutura, nunca o payload.
