# 0029 — Cache com prova e produção conferida pelo render

**Contexto.** Duas decisões anteriores confiavam em nomes. O cache por conteúdo (ADR 0014) usava a
etiqueta `hash-` como se só a main a gravasse. As regras de produção (PRD001, REL002, SIG002,
CFG011, ENV001) olhavam os arquivos do overlay, mas o que o cluster roda é o **render** dele, que
também depende da base, dos componentes e dos patches.

**Decisão 1: imagem reaproveitada só com prova.** A etiqueta sugere um digest; nunca prova.

| Gate `signature` | O que prova que a imagem é da main |
|---|---|
| ligado (`block`) | assinatura da main (identidade do ADR 0027) que diga o target e o hash de conteúdo |
| ligado sem bloquear (`warn`, `observe`) | a assinatura ou o registro do git |
| desligado (wood, bronze) | o registro do git: `hermes-origem.yaml` da main com o mesmo target, imagem, digest e hash, batendo com o overlay ao lado |

- A assinatura passa a levar `hermes.target` e `hermes.hash`. O `hermes-origem.yaml` passa a levar
  `hash_conteudo`.
- Imagem reaproveitada **nunca é assinada de novo**: o job de assinatura só confere a que existe.
- Com assinatura ligada, o digest registrado no git também é candidato (conferido por assinatura):
  regravar a etiqueta não faz a main reconstruir.
- Sem prova, a imagem é reconstruída e o relatório mostra `CAC001`. Registry ou rede fora do ar é
  `INF001`, não "sem prova".
- Imagem de linha de manutenção não recebe o vínculo: não vira imagem da main.

*Uma reconstrução por target.* Imagens anteriores a esta versão não têm o vínculo. No primeiro
push que selecionar o target (o PR que atualiza o engine seleciona todos), ele é reconstruído com a
mesma versão SemVer e sobe pela cadeia como qualquer build. Se o build é reprodutível, o digest é o
mesmo e nada é promovido. A entrega em produção de uma versão já liberada sai sem tag nem Release,
como no ADR 0014. Para não promover tudo de uma vez, atualize o engine junto de uma entrega.

*Sem promoção infinita.* O merge de uma promoção nunca conta como build novo, e `infra/` não
seleciona target. Build que muda de digest a cada vez só é refeito até a primeira entrada no
ambiente (git) ou a primeira assinatura. Nesse intervalo, um push a mais refaz a imagem e
substitui o PR aberto.

**Decisão 2: produção é o que o overlay renderiza.** No PR (e na fila), o engine compara cada
overlay de produção, e de ambiente congelado, antes e depois:

1. **Alcance.** Pelo git, junta os arquivos de todas as pastas `kustomization` que o overlay usa.
   Alcance igual dos dois lados = nada mudou, sem contêiner. É o caso da maioria dos PRs.
2. **Render.** Se difere, roda `kustomize build` dos dois lados, só com esses arquivos e sem rede, e
   compara o texto. "Antes" é a ponta da base no merge que o CI testa: PR de outra pessoa não conta.
3. **Render diferente** = o PR muda o ambiente, venha o arquivo de onde vier: valem PRD001 e ENV001.

Em produção, com render diferente:

- **CFG011:** toda imagem renderizada é `<registry da org>/<nome>@sha256:...`, sem tag;
- **REL002 e SIG002:** toda imagem que não estava no render anterior;
- **CFG010:** o overlay renderiza;
- **CFG015:** um só `kustomization` por pasta, sem campo fora da lista, referência remota ou fora do
  repositório, link simbólico nem submódulo. Nos demais ambientes, só o `kustomization` único.

O PR urgente (HOT008) aceita exatamente o registro, o `kustomization.yaml` e o
`hermes-origem.yaml` de cada target, e o overlay só pode mudar a imagem. O git é lido com `-z`
(nomes fora do ASCII) e a credencial do registry só vai para o registry da org.

**Como mudar a base (ex.: réplicas).** No mesmo PR: edite e peça a aprovação de um aprovador de
produção, que o PRD001 cobra. Não precisa de candidata, porque a imagem é a mesma. Para aplicar só
em um ambiente não produtivo, use um patch no overlay dele.

**Consequências.**
- Mudança de base que antes só pedia a revisão comum passa a pedir aprovador de produção.
- Comentário, documentação ou arquivo que não chega ao render não pede nada.
- Sidecar ou job com imagem pública na produção passa a reprovar **o próximo PR que mude aquele
  overlay**: faça dele um target (`FROM` por digest) ou troque por imagem da org. Confira antes de
  atualizar: `kustomize build <overlay> | grep image:`.
- Base remota e chart Helm inflado pelo Kustomize não são aceitos em produção.
- Custo medido: nada no PR que não toca manifesto; de 2 a 6 s nos demais.
- Sem contêiner (`hermes ci` local, sem `--execute`), qualquer diferença no alcance conta.
- O render usa a versão do Kustomize do engine e as restrições padrão. Outras opções no Argo CD
  (`--enable-helm`, `LoadRestrictionsNone`) não são suportadas.
