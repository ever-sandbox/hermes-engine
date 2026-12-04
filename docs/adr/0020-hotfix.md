# 0020 — Hotfix: correção urgente direto para produção

> Linha `release/X.Y` (corrigir só a versão em produção): ver
> [ADR 0026](0026-linha-de-manutencao.md), que reaproveita o PR urgente daqui.

**Contexto.** O caminho normal até a produção é longo de propósito: build, dev, homolog,
candidata, aceite (UAT) e aprovação (ADR 0007, 0012). Quando a produção está quebrada, esse
caminho atrasa a correção. O `hermes.yml` v2 já tinha o canal `hotfix_pr` e o bloco
`ciclo.hotfix` (`declarantes`, `aprovadores`, `posmortem_horas`, `exigir_incidente`), mas nada
os usava.

O que se quer: corrigir rápido, sem abrir uma porta para pular a governança.

**Decisão.**

1. **Declarar.** O dev abre um PR da branch `hotfix/<nome>` para a `main`. Além das regras de
   sempre, o `Hermes CI` aplica (no `pull_request` e na fila de merge, com a política da
   **base**, ADR 0003):
   - **HOT001:** o hotfix precisa estar ligado na base (bloco `ciclo.hotfix` e `hotfix_pr` em
     `ciclo.canais`). Sem isso, ou com `hermes.yml` inválido, a branch é recusada.
   - **HOT002:** o autor do PR precisa estar em `declarantes` (login ou time `<org>*<time>`).
   - **HOT003:** com `exigir_incidente`, o título traz a chave do incidente, ex.: `[INC-123]`.
   - **HOT004:** o título é `fix` sem `!`. Hotfix só corrige (versão PATCH).
   - **HOT005:** nenhum hotfix novo entra enquanto houver pós-mortem vencido.
2. **Depois do merge.** A cadeia normal segue (build, PR para dev etc.). Se o commit veio de
   um PR `hotfix/`, o Hermes também abre **um** PR urgente
   `hermes: hotfix <N> para <prod> (<sha7>)`, que:
   - leva para o primeiro ambiente de produção os digests **deste build**, só dos targets que o
     plano selecionou e que diferem da produção;
   - grava o registro `.hermes/hotfix/<N>.yml` (N sequencial no repositório) com incidente,
     declarante, PR, motivo, targets, digests, versões, `criado_em`, `posmortem_ate` (merge +
     `posmortem_horas`) e `posmortem_url: ""`;
   - fecha a candidata e a promoção de produção abertas, com um comentário. A cadeia normal
     recomeça sozinha no próximo merge, já com a correção.
3. **Aprovar.** No PR urgente:
   - **HOT006:** precisa de APPROVED de alguém em `hotfix.aprovadores` que não seja o autor do
     PR nem o declarante. O modo desenvolvimento vale como no PRD001 (etiqueta
     `hermes:aprovado`). O PRD001 não se aplica a este PR: a aprovação de hotfix o substitui.
   - **HOT008:** o PR precisa ser exatamente o que o Hermes abriria: um registro novo e
     válido, overlays só da produção e só dos targets do registro, com os mesmos digests, e o
     PR de origem mergeado de uma branch `hotfix/` pelo declarante. Só assim os digests do
     registro dispensam a candidata no REL002.
   - Depois do merge, valem as ações de produção: smoke (se ligado) e as tags de versão e o
     Release dos targets do hotfix.
4. **Pós-mortem.** Vence em `posmortem_ate`. Para registrar, abra um PR comum que só troca
   `posmortem_url: ""` por um link `https://`.
   - **HOT007:** num PR comum, `.hermes/hotfix/` só aceita essa mudança. Criar, apagar ou
     mudar outro campo do registro é recusado.
   - **HOT005** vencido bloqueia hotfix novo e aparece como aviso no relatório (e no comentário)
     de todos os outros PRs e pushes.
   - **HOT009** (aviso no `hermes validate`, `hermes doctor` e no CI): `ciclo.hotfix` escrito,
     mas sem efeito (falta o canal `hotfix_pr` ou um ambiente de produção).

Para ligar, no `hermes.yml`:

```yaml
ciclo:
  canais: [pull_request, merge_main, hotfix_pr]
  hotfix:
    declarantes: [acme*plantao]
    aprovadores: [acme*lideres]
    posmortem_horas: 48
    exigir_incidente: true
```

**Consequências.**
- A correção chega à produção com dois PRs e duas pessoas além do declarante, sem candidata.
- **Sem conta de bot.** A automação usa um token pessoal (PAT). O Hermes reconhece o PR
  urgente pelo título e pela branch, por isso o HOT008 confere o conteúdo por inteiro. O dono
  do PAT é o autor do PR urgente e nunca conta como aprovador dele (fora do modo dev). Quando
  houver um GitHub App, dá para exigir também o autor do PR.
- O hotfix sai da `main`. Se a `main` já tem outra mudança ainda não liberada **no mesmo
  target**, ela vai junto. Para corrigir só a versão em produção, use a linha
  `release/X.Y` (ADR 0026).
- Ambiente congelado (`ciclo.entrega.pausar`) continua barrando o PR urgente (ENV001). O PR é
  aberto mesmo assim, com um aviso; depois de descongelar, atualize a branch dele.
- Os digests do registro não têm ligação criptográfica com o build. A garantia vem do HOT008,
  da aprovação de hotfix e, nos níveis com assinatura, do SIG002.
- Dois hotfixes ao mesmo tempo ganham números diferentes (o Hermes olha os PRs urgentes
  abertos).

**Atualização.** O HOT008 confere a lista exata de arquivos e o HOT006 aplica os quatro olhos
([ADR 0029](0029-cache-e-producao-conferidos.md) e [ADR 0030](0030-quem-pode-aprovar.md)).

**Atualização ([ADR 0028](0028-entrega-reconciliada.md)).** Target retomado de um push anterior não entra
no PR urgente. Digest em quarentena na produção é barrado nele (QUA001). Execução antiga não abre o PR
urgente se a produção já mudou.
