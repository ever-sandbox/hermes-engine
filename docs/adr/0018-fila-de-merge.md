# 0018 — Fila de merge reavalia o PR contra a main atual

> **Atualização ([ADR 0040](0040-fila-de-merge-por-repositorio.md), v0.45.0):** cada repositório
> pode escolher a própria fila no `hermes.yml` (`fila_de_merge`), se a org deixar.

**Contexto.** O check `Hermes CI` de um PR vale para a base que ele viu. Se a `main` muda depois
(por exemplo, um PR que congela um ambiente em `ciclo.entrega.pausar`), o PR ainda pode ser
mergeado com o check antigo (ADR 0016, consequências). As saídas eram duas:

- **`strict_required_status_checks_policy`.** Obriga a branch a estar atualizada com a `main`.
  Mas o auto-merge do GitHub não atualiza a branch sozinho, e a cadeia de promoção do Hermes
  ficaria parada a cada merge concorrente.
- **Fila de merge (`merge_group`).** O GitHub testa "main atual + PR" antes de mergear. O
  caller já escuta `merge_group`.

**Decisão (v0.24.0).**

1. Com `governanca.fila_de_merge: true`, o ruleset `hermes-main` exige a fila, com squash e
   **um PR por vez** (`max_entries_to_build: 1`, `max_entries_to_merge: 1`). Assim o grupo
   testado é exatamente "main atual + este PR", e cada push na `main` traz um único commit.
   O `hermes promote` decide a etapa seguinte pelo assunto desse commit e não pode receber dois
   commits no mesmo push.
2. Na fila, o Hermes descobre o PR pela branch `gh-readonly-queue/<base>/pr-<N>-<sha>` e lê
   título e branch pela API. As regras de PR rodam de novo contra a `main` atual: CMT001,
   ENV001 (ambiente congelado), PRD001/ACE001 (aprovações) e REL001/REL002. Se a API falhar,
   o CI sai com código 4: a fila não aprova às cegas.
3. O comentário do relatório continua só no evento `pull_request` (ADR 0017): a fila não
   comenta.

**Consequências.**
- Fecha o caso do ADR 0016: um PR verde de antes do congelamento é reprovado na fila.
- Cada PR roda o CI duas vezes (no PR e na fila). O cache por conteúdo (ADR 0014) reaproveita
  as imagens, então a segunda execução é curta.
- Um PR por vez serializa os merges. Para o volume atual isso basta; agrupar exige que o
  `hermes promote` trate vários commits por push.
- O auto-merge do Hermes (`enablePullRequestAutoMerge`) passa a colocar o PR na fila quando os
  checks ficam verdes.

**Atualização ([ADR 0028](0028-entrega-reconciliada.md)).** A fila serializa os merges, não as execuções
de push. A ordem entre elas vem da ancestralidade na main, sem `concurrency`.
