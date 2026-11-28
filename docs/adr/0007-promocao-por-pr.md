# 0007 — Promoção por PR de digest

**Contexto.** Promover recompilando, ou com tags móveis, faz o que roda em produção não ser o
que foi testado. Pipelines que aplicam direto no cluster não deixam trilha revisável.

**Decisão.** Um ambiente é um ponteiro de digest em
`infra/kubernetes/kustomize/<alvo>/overlays/<env>/kustomization.yaml`. Depois de um push
confiável com imagens novas, `hermes promote` abre um PR para o primeiro ambiente. Quando um
PR de promoção para X é mergeado, ele abre o PR para o ambiente seguinte com o **mesmo
digest**.
- Ambiente `automatico` recebe auto-merge.
- Ambiente em `entrega.pausar` é pulado.
- Produção exige APPROVED de um aprovador que não seja o autor (`PRD001`); o caller reavalia
  em `pull_request_review`.
- O Argo CD aplica depois do merge.

**Consequências.** Toda mudança de ambiente é um PR com trilha. Os PRs precisam ser abertos
com `HERMES_PAT`, porque os abertos com `GITHUB_TOKEN` não disparam o CI. Smoke pós-deploy,
candidata rc e rollback assistido ficam como próximos passos.
