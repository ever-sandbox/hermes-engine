# 0012 — Candidata e aceite (UAT) antes da produção

**Contexto.** Promover direto de homolog para prod levava um conjunto que podia mudar até o
merge, e não havia registro de quem aceitou o quê. O ciclo documentado no jenkins-mtenant
congelava a candidata e exigia aceite antes da produção.

**Decisão.**
- **Candidata.** Quando uma promoção para o ambiente anterior à produção entra (e o smoke
  passa), o Hermes não abre a promoção de prod. Ele abre o PR da candidata com o manifesto
  `infra/releases/candidata-<N>.yaml`:
  - contém só os digests que diferem de prod;
  - a numeração é sequencial;
  - uma candidata nova substitui a anterior ainda aberta. O Hermes fecha a anterior com o
    comentário "Candidata substituída pela candidata N por #PR." e a etiqueta
    `hermes:substituido`. Candidata fechada sem essa etiqueta foi reprovada.
  - depois de abrir o PR, o Hermes grava a etiqueta `rc.<N>` em cada imagem, no mesmo digest
    (`crane tag`). É só rótulo: o deploy segue por digest. Antes do merge, uma candidata que
    substitui a anterior reaproveita o número e move a etiqueta (`rc.<N>` e
    `vX.Y.Z-rc.<N>`); senão o rótulo ficaria na imagem da candidata descartada. Com o manifesto
    `candidata-<N>.yaml` na branch padrão (conferido na API na hora de etiquetar, não no
    checkout), o número não volta a ser usado e a etiqueta nunca mais se move. Registry que não
    responde, ou que nega acesso, não conta como "etiqueta inexistente": nada é gravado e a
    linha aparece nas ações. `vX.Y.Z` nunca se move. Falha ao etiquetar aparece nas ações do relatório e não desfaz a candidata.
- **Aceite (UAT).** ACE001 bloqueia o PR da candidata até haver APPROVED de quem pode aceitar:
  `aceite` do ambiente de produção ou, se vazio, `aprovadores`; o autor não conta. Fechar o
  PR é reprovar.
- **Produção.** O merge da candidata abre o PR de prod com:
  - os overlays nos digests do manifesto;
  - o registro `infra/releases/aceite-candidata-<N>.yaml` (hash do manifesto, PR e quem aceitou);
  - o `hermes-origem.yaml` de cada alvo com o campo `candidata: <N>`;
  - o título "hermes: promover <prod> com a candidata <N> (<sha7>)".

  PRD001 continua exigindo a aprovação de produção.
- **Anti-bypass:**
  - REL002: todo digest novo num overlay de produção precisa estar numa candidata aceita. O CI
    confere o hash do manifesto da base e reconfere o aceite na API (PR mergeado, contendo o
    manifesto e com aprovação válida).
  - REL001: o que já está em `infra/releases/` não muda nem some.

**Consequências.**
- São dois PRs humanos até prod (aceite e aprovação), ambos com trilha no Git.
- Rollback em prod só volta para um digest que já esteve numa candidata aceita.
- Pendente: CHANGELOG e SemVer por target (`vX.Y.Z-rc.N`) e bloqueio de escrita da etiqueta no
  registry.

**Atualização.** Quem pode aceitar e aprovar: quatro olhos, no [ADR 0030](0030-quem-pode-aprovar.md).

**Atualização ([ADR 0028](0028-entrega-reconciliada.md)).** A candidata nova leva os targets da que
substitui e os da produção aberta. O PR de produção leva também os targets da produção que substitui,
cada um pela sua candidata aceita, com um registro de aceite por candidata. Digest em quarentena fica
de fora, com o motivo no PR. Candidata aberta com o mesmo conjunto é mantida.
