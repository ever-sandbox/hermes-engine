# 0032 — Um job por gate

**Contexto.** Até a v0.37, todos os gates rodavam num passo só (`hermes ci --execute`) dentro do job
`plano e gates`. Para quem abre o PR, isso tinha quatro problemas:

- Um X vermelho dizia só `plan: failure`, sem nome de gate.
- O log misturava a saída dos scans e das ondas de teste, que rodavam em paralelo.
- O achado guardava só um trecho do log (10 linhas de erro e as 5 últimas) e no máximo 30 linhas
  do scanner.
- Um título fora do padrão (CMT001) esperava todos os scans e testes terminarem.

Em 2026-11-30 a decisão tinha sido manter um job só. Em 2026-12-07 ela foi revista: o Hermes
precisa ser bom para humanos, e cada gate precisa de uma saída completa e só dele.

**Decisão.**

1. **Um job por gate** no `ci.yml` reutilizável:
   - **Política** (`hermes ci --gate politica`) avalia as regras (título, governança, aprovações,
     congelamento, hotfix, linhas), o plano, as versões e a validação dos overlays. A saída `gates`
     do job (`,secrets,sast,`) lista os gates que rodam. O `build` entra também no push que publica,
     mesmo com o gate desligado.
   - **Segredos, SAST, Vulnerabilidades, Licenças (SCA), SBOM, Build e testes e Assinatura**
     rodam um gate cada um, em paralelo, com `hermes ci --execute --gate <gate>`. Os passos são os
     mesmos em todos os jobs (âncora YAML `passos-gate`); só muda `HERMES_GATE`.
   - **Build da imagem.** No PR, constrói sem publicar e roda mesmo com outro gate vermelho: o dev
     vê tudo de uma vez. No push, publica só se nenhum gate falhou nem foi cancelado.
   - **Relatório** (`hermes relatorio juntar`) junta as partes `hermes-report-<job>.json` num
     `hermes-report.json` com o contrato de sempre. Cada gate leva os achados dele e a duração
     (`seconds`). Um gate esperado sem parte (job morto ou cancelado) vira INF001, nunca aprovação.
     O job reprova quando o relatório reprova. Não roda código do PR. O SHA-256 que o `assinar`
     confere passa a vir dele.
2. **Saída completa por gate.** O resumo do job mostra só o gate dele. O log traz a saída inteira,
   num grupo por alvo ou scanner, e cada achado com arquivo e linha vira anotação no PR (até 50 por
   job, limite do Actions). O corte do log continua só no comentário do PR.
3. **O vermelho diz o que é.** O status `Hermes CI` diz o gate e a regra, por exemplo
   `1 gate falhou: Segredos (SEC001)`. Falha de infraestrutura aparece como tal. Quando o único
   motivo é esperar alguém (PRD001, ACE001, HOT006, GOV010), o status fica `pending`, e não
   `failure`, com a mensagem "aguardando aprovação". O merge continua bloqueado, porque o ruleset
   exige `success`.

**O que não muda.**

- O único check obrigatório continua `Hermes CI` (ADR 0006). Os jobs de gate aparecem na lista de
  checks do PR como `hermes / Segredos` e afins, mas o ruleset não depende desses nomes.
- Quem roda código do PR continua sem environment, id-token nem token de automação. Só o `build`
  tem `packages: write`.
- O caller dos repositórios não muda: basta trocar o `engine-ref`.

**Consequências.**

- Cada job sobe o próprio Dagger e baixa as próprias imagens, o que custa cerca de 30 a 60 s a mais
  por job. Como os jobs correm em paralelo, o tempo total do PR quase não muda, mas o consumo de
  minutos do Actions cresce.
- Um bloqueio de política aparece em segundos, no job **Política**, sem esperar os scans.
- `hermes ci` sem `--gate` continua funcionando como antes (tudo num processo), para uso local e
  para callers antigos.
- O laboratório do E2E passou a imitar `contains()`, `needs.*.result` e o download por padrão
  (`pattern` com `merge-multiple`).

**Atualização (v0.38.2): entrega com gate pulado.** Sem função de estado no `if:`, o Actions aplica
`success()` a todos os ancestrais do job, e não só aos `needs` diretos. No nível `wood`, os jobs de
SAST, SCA e afins são pulados; o `assinar` e a `entrega`, que dependem do Relatório, eram pulados
junto, e o push da `main` ficava vermelho sem entregar (v0.38.1). Os dois passam a usar
`!cancelled()` e conferem cada `needs` à mão. Um teste de workflow proíbe job sem função de estado
com ancestral que pode ser pulado, e o laboratório do E2E imita a regra dos ancestrais.
