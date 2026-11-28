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
