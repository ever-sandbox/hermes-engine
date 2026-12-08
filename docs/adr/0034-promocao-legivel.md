# 0034 — Promoção legível, com os 5 PRs

**Contexto.** Do PR de código até produção são 5 PRs no ciclo padrão: código → dev → homolog →
candidata → prod. Cada um tem motivo (ambientes são arquivos na `main`, a mesma imagem anda por
digest, aceite e aprovação de produção são revisões de PR). O problema era a leitura: quem abria o
PR de código não sabia onde a mudança estava, os PRs de promoção não diziam em que etapa estavam,
de qual versão para qual iam, quem podia aprovar nem como voltar atrás, e não havia comando que
mostrasse o que roda em cada ambiente.

**Decisão.** Manter os 5 PRs e explicar cada um.

1. **Caminho no PR de código.** A entrega mantém um comentário **Caminho até produção** no PR de
   código: `código ✅ → dev ✅ → homolog ⏳ → candidata ○ → prod ○`, a versão de cada target e o
   próximo passo, com o número do PR e quem precisa agir. Onde a mudança está sai só do git: um
   ambiente a tem quando a origem (`hermes-origem.yaml`) de cada target que o PR mudou é o commit
   dele ou um mais novo. A cada push na branch padrão, a entrega olha os 30 commits mais recentes
   e só escreve nos PRs que mudaram de etapa naquele push. Falha ao escrever vira um aviso no log;
   nunca para a entrega.
2. **Títulos com etapa e versões.** O começo do título não muda (o portal e quem filtra PRs leem
   `hermes: promover <env> (<sha7>)` e `hermes: candidata <N> para <env> (<sha7>)`); o fim ganha a
   etapa e as versões: `· etapa 3/5 · loja-api 1.3.2 → 1.4.0` (até dois targets, depois `+N`).
3. **Corpo com o que fazer.** Cada PR de promoção mostra o caminho com a etapa dele, a versão de
   antes e a de agora de cada target e uma tabela **O que acontece**: quem aprova, o que acontece
   depois do merge e como voltar atrás (workflow `hermes-rollback`; na candidata, fechar o PR).
4. **`hermes ambientes`.** Mostra a matriz de targets por ambiente (versão e digest) e, com
   token, os PRs abertos que esperam alguém. `--json` dá a mesma matriz para scripts.

As etapas vêm do ciclo do `hermes.yml`: o PR de código, os ambientes na ordem de `promove_de` e,
antes do ambiente de produção que promove de outro, a candidata (ADR 0012).

**Consequências.**

- O dev acompanha o próprio PR sem abrir os PRs do Hermes; quem aprova sabe, no próprio PR, o que
  está aprovando e o que vem depois.
- A entrega faz algumas leituras a mais do git e, só quando algo mudou de etapa, uma escrita por PR
  de código.
- O aviso do Teams de aprovação pendente (ADR 0024) já dizia quem aprova; continua igual.
