# 0007 — Promoção por PR de digest

**Contexto.** Promover recompilando, ou com tags móveis, faz o que roda em produção não ser o
que foi testado. Pipelines que aplicam direto no cluster não deixam trilha revisável.

**Decisão.** Um ambiente é um ponteiro de digest em
`infra/kubernetes/kustomize/<alvo>/overlays/<env>/kustomization.yaml`. Depois de um push
confiável com imagens novas, `hermes promote` abre um PR para o primeiro ambiente. Quando um
PR de promoção para X é mergeado, ele abre o PR para o ambiente seguinte com o **mesmo
digest**.
- Ambiente `automatico` recebe auto-merge.
- Ambiente em `ciclo.entrega.pausar` fica congelado: o Hermes não abre promoção, candidata nem
  PR de produção para ele (a cadeia para ali; não pula para o seguinte). Desde a v0.21.0, isso
  vale também para uma candidata aberta antes do congelamento.
- Produção exige APPROVED de um aprovador que não seja o autor (`PRD001`); o caller reavalia
  em `pull_request_review`.
- O Argo CD aplica depois do merge.

**Consequências.** Toda mudança de ambiente é um PR com trilha. Os PRs precisam ser abertos
com `HERMES_PAT`, porque os abertos com `GITHUB_TOKEN` não disparam o CI. Smoke pós-deploy,
candidata rc e rollback assistido ficam como próximos passos.

**Atualização: reexecução.** Promoção, candidata, PR urgente e rollback podem ser reexecutados
depois de uma queda no meio ("Re-run" do job). Para o mesmo commit:
- PR já mergeado: nada é feito, nem fechamento de outros PRs;
- branch existente: o que falta é gravado e o que já está certo não ganha commit novo (a
  aprovação dada continua valendo). Branch com arquivo a mais é refeita;
- PR já aberto: atualizado no lugar, com o auto-merge e o pedido de revisão que faltarem;
- PR urgente de hotfix: o número já usado pelo commit é mantido;
- rollback de outro target no mesmo commit entra no PR já aberto, sem desfazer o primeiro.

**Atualização.** Produção muda também pelo render (base, patch, componente): ver
[ADR 0029](0029-cache-e-producao-conferidos.md). Quem conta como aprovador: [ADR 0030](0030-quem-pode-aprovar.md).

Reexecutar um commit antigo não substitui a promoção de um mais novo, e o PR novo leva os targets
do que substitui ([ADR 0028](0028-entrega-reconciliada.md)).
