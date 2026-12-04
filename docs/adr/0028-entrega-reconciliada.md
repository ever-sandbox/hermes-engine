# 0028 — Entrega calculada da main, sem perda nem regressão

**Contexto.** A entrega confiava em "este push, agora". Três efeitos indesejados:

- um PR novo substituía o anterior levando só os targets dele;
- um push cuja execução falhou só era retomado por reexecução manual, e uma execução antiga podia
  substituir a promoção de uma mais nova;
- o digest que um rollback tirou do ambiente voltava no segundo rollback ou na promoção seguinte.

**Decisão.** Um desenho só: o estado desejado de cada ambiente é calculado da **main no momento da
entrega**. Não há serviço, banco nem comando agendado.

1. **O que falta no primeiro ambiente.** O `hermes-origem.yaml` do overlay diz o commit do build que
   está lá. O target está pendente quando o conteúdo dele (hash dos blobs do git, ADR 0014) na main
   difere do conteúdo naquele commit. No push que publica, o plano seleciona os targets do push **e**
   os pendentes (`resumed: true` no relatório). Assim o push que falhou, foi cancelado ou ainda
   espera o merge é retomado pelo próximo, inclusive pelo merge de uma promoção.
   - A decisão sai só do git. O digest sai só do relatório conferido desta execução (ADR 0027), com a
     prova do ADR 0029 se foi reaproveitado: nunca de etiqueta, artefato antigo ou branch de PR.
   - Target sem origem confiável no overlay fica como antes: entra quando ele próprio muda.
   - Target retomado nunca entra no PR urgente de hotfix daquele push.
2. **O que falta nos demais.** Os digests do overlay de origem (`promove_de`) que diferem dos do
   destino, na ponta da main.
3. **Substituir sem descartar** (`services/replacing`). O PR novo leva os targets dos PRs que
   substitui: na cadeia, na promoção com `--target`, na candidata (que também leva os da produção
   aberta) e na produção (pela candidata aceita de cada target, com o aceite reconferido). Do PR
   antigo saem só nomes de targets. O que não é mais válido sai com o motivo no PR novo, no
   comentário do antigo e no log. Se um build não trouxer um target ainda pendente do PR antigo,
   nada é aberto nem fechado.
   - PR aberto que já faz a mesma mudança é mantido: não perde aprovação nem recomeça o CI.
   - **Quem pediu não se perde** (ADR 0030). O PR que une, completa ou refaz outros leva no commit o
     `Pedido-por` de todos eles e das candidatas que eles levavam. Rumo à produção, leva também quem
     empurrou commit nos substituídos. Pedir de novo o mesmo PR acrescenta a pessoa, e um PR que a
     esconderia não é mantido. Na produção, pessoas ilegíveis na API param a substituição.
   - Promoção que entra só fecha o rollback aberto dos **mesmos** targets.
   - **Sem branch morta.** O PR fechado pelo Hermes leva a branch junto. No fim de cada
     substituição, as branches `hermes/*` da família que sobraram de PRs já fechados ou mergeados
     (fechados à mão, por versão antiga ou sem `delete_branch_on_merge`) são apagadas. A do PR
     aberto e a que ainda não tem PR (execução no meio) ficam; branch já apagada não é erro.
4. **Ordem por ancestralidade.** O job busca a ponta da main antes de agir. Sem ela, não entrega.
   - Commit fora do histórico da main: nada.
   - Build antigo: entrega só o target cujo código ainda é o da ponta e cujo ambiente não tem build
     igual ou mais novo.
   - Merge antigo de promoção: se o ambiente já mudou, a próxima etapa é da execução mais nova.
   - PR de commit mais novo nunca é fechado; se aparecer no meio, o mais antigo se retira.
   - A branch do PR nasce da ponta, e a configuração (inclusive `pausar`) é a da ponta.
   - Reexecutar um `hermes-rollback` antigo é recusado se o ambiente mudou depois do pedido.
5. **Etapa não terminada** (`services/catch_up`). O merge de promoção ou de candidata cuja execução
   falhou (status `Hermes CI` de erro, ou nenhum status depois de duas horas) tem a etapa feita pela
   próxima execução. Só o último commit de cada ambiente conta. Etapa cujo PR já existiu não é
   refeita: fechar o PR continua sendo uma decisão.
6. **Sem `concurrency` nos jobs de entrega.** O GitHub guarda um só pendente por grupo: com três
   merges seguidos, a entrega do meio seria cancelada e a main ficaria vermelha. Execuções
   sobrepostas se resolvem por ancestralidade, idempotência e reaproveitamento da branch ou do PR
   criado pela outra. A reescrita de um PR aberto troca a ref uma vez só: queda no meio não o esvazia.
7. **Quarentena.** Calculada do histórico dos overlays na main, por target e ambiente: um commit que
   tira um digest e volta só a digests que o overlay já teve, sem ser merge de promoção ou hotfix, é
   um rollback, e o digest que saiu fica rejeitado.
   - *Por que não um arquivo de estado:* ele dependeria de todo rollback gravá-lo (um revert manual
     ou um engine antigo não gravariam) e poderia ser apagado num PR. O histórico não pode.
   - Vale também o **conteúdo**: a imagem reconstruída do mesmo código (`hash_conteudo` da origem) fica
     de fora. Se a versão restaurada tem o mesmo conteúdo, só o digest é rejeitado.
   - O rollback escolhe o último digest **não rejeitado**. Com `target` e `digest`, vai para um
     digest já usado naquele ambiente e não rejeitado.
   - Promoção, candidata, produção e PR refeito omitem o digest rejeitado e dizem por quê. A promoção
     sob demanda de um target rejeitado é recusada (código 3).
   - O PR de qualquer pessoa que o faça entrar é barrado (**QUA001**), contra a main atual. Vale também
     a rejeição do ambiente anterior (`promove_de`), menos para rollback com prova e hotfix.
   - **Liberação:** um PR só com `.hermes/quarentena/<nome>.yml` novo, citando o commit do rollback
     (**QUA002**), aprovado por um aprovador de produção que não seja o autor (**QUA003**). A liberação
     não muda nem some e vale para aquele rollback: uma nova rejeição pede outra.
     `hermes quarentena` mostra o que está rejeitado e o arquivo pronto.
   - Digest que voltou a entrar sai da quarentena. Um rollback anterior a esta versão cujo digest já
     voltou não trava nada.
8. **Merge de rollback** roda o smoke dos targets que voltaram. Se falhar, avisa e para: não há
   rollback em cascata.

**Alternativas descartadas.**
- *Reconciliação agendada:* a cada push já se calcula o que falta. Sem push, a reexecução do run
  resolve. Um agendamento abriria PRs sem ninguém pedir.
- *Ler os digests do PR substituído:* a branch é editável.
- *Procurar a imagem por `hash-` no registry:* etiqueta móvel não prova o que foi construído.
- *`concurrency` com fila:* perderia entregas (item 6).

**Consequências e limites.**
- Um target com teste quebrado na main continua pendente e reprova o push seguinte, de qualquer
  target, até ser corrigido. É falha fechada.
- Enquanto uma promoção espera (primeiro ambiente manual, por exemplo), os targets dela são testados
  de novo em cada push; a imagem vem do cache.
- Merges de código mais rápidos que o CI do PR de dev adiam esse PR a cada build novo. Nada se perde.
- A retomada usa a imagem que o `hermes ci` construiu ou reaproveitou com prova nesta execução
  ([ADR 0029](0029-cache-e-producao-conferidos.md)).
- Digest sem `hash_conteudo` na origem (builds anteriores ao ADR 0029) fica em quarentena só pelo
  digest. Mudar só a imagem base para corrigir um conteúdo rejeitado pede liberação.
- Smoke que falha continua voltando todos os targets reprovados do ambiente (ADR 0010), e todos os
  digests ficam em quarentena.
- A etapa de um **merge de rollback** que falhou não é refeita por outra execução: reexecute o run.
- O PR urgente do hotfix continua fechando a candidata e a produção abertas (ADR 0020).
- Sem push novo e sem reexecução, uma entrega que falhou fica parada (avisos no Teams, ADR 0024).
- Quem escreve no repo pode publicar um status falso. O pior efeito é não refazer uma etapa ou
  repetir uma idempotente.

**Atualização: um commit por PR.** Abrir ou atualizar um PR do Hermes grava a branch inteira pela Git
Data API (árvore, commit e, por último, a ref). Antes era um commit e um push por arquivo: com muitos
targets, a atividade da branch passava do limite da checagem de quatro olhos (ADR 0030), e uma queda
deixava a branch pela metade.
- A branch nasce já com os arquivos. Completar acrescenta um commit, sem forçar a ref: push de outra
  pessoa no meio faz a execução falhar em vez de ser apagado.
- Nada difere = nenhum commit novo (a aprovação continua). Rodapés, reexecução e remoção de arquivo
  não mudaram. Branch pela metade de um engine anterior é completada.
- Mesma permissão (Contents: write) e mesma autoria: o commit não informa autor, então vale a conta
  do token. O GitHub assina o da App; o do PAT continua sem assinatura, como antes.
