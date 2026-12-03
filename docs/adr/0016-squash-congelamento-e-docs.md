# 0016 — Squash pelo PR, ambiente congelado e docs fora do hash

**Contexto.** Os testes de ponta a ponta da v0.20 e da v0.21 mostraram quatro furos:

- **Versão.** A versão de cada target sai da mensagem do commit na `main` (ADR 0013). O
  GitHub montava o squash com `COMMIT_OR_PR_TITLE` e `COMMIT_MESSAGES`. Num PR de um commit
  só, o assunto era a mensagem do commit, não o título. Nos outros PRs, cada commit
  intermediário (`* feat: ...`) entrava no corpo e também mudava a versão.
- **Congelamento.** Um ambiente em `ciclo.entrega.pausar` deixava de receber PRs novos
  (ADR 0007), mas um PR de promoção ou de produção aberto antes do congelamento ainda podia ser
  mergeado.
- **Documentação.** Só o target na raiz deixava `docs/`, `mkdocs.yml` e `catalog-info.yaml`
  fora do hash de conteúdo (ADR 0014). No monorepo, mudar a documentação de um target
  reconstruía a imagem e gerava versão nova.

Os ADRs 0007, 0013 e 0014 continuam valendo. Este ADR junta as decisões da v0.21.0 e da
v0.23.0 sobre esses pontos.

**Decisão.**

1. **Título do PR em Conventional Commits (v0.21.0).** O CMT001 reprova o PR cujo título não
   segue `<tipo>(<escopo>)!: <descrição>`. É bloqueante e não dispensável. PRs do próprio
   Hermes (branch `hermes/`) ficam de fora. O caller escuta `pull_request: edited` para
   reavaliar quando o título muda.
2. **Só squash, com título e corpo do PR (v0.21.0 e v0.23.0).** O `hermes setup org` deixa
   só o squash ligado e, desde a v0.23.0, configura `squash_merge_commit_title: PR_TITLE` e
   `squash_merge_commit_message: PR_BODY`. O título validado pelo CMT001 vira o assunto do
   commit. Os rodapés `Versão: <alvo>=<nível>` e `BREAKING CHANGE:` vão no corpo do PR. Os
   commits intermediários não entram mais na mensagem. Linhas `* tipo: ...` no corpo ainda
   contam como commits, para ler o histórico antigo e para quem escreve o corpo assim de
   propósito.
3. **Ambiente congelado barra tudo (v0.21.0 e v0.23.0).** Um ambiente em
   `ciclo.entrega.pausar` não recebe promoção nem candidata. O merge de uma candidata aceita
   também não abre o PR de produção, mesmo que ela tenha sido aberta antes do congelamento
   (v0.21.0).
   Desde a v0.23.0, a regra **ENV001** fecha o caso do PR aberto antes do congelamento. No CI
   do PR, o `Hermes CI` reprova quando o PR altera um overlay
   (`infra/kubernetes/kustomize/<alvo>/overlays/<env>/...`), uma candidata ou um aceite de
   ambiente congelado. Para candidata e aceite, o ambiente é o `para` do manifesto. A regra é
   bloqueante, da classe POLICY e não dispensável. O `pausar` vem da branch base (ADR 0003):
   descongelar no próprio PR não libera o PR. É preciso descongelar num PR próprio antes.
   - **Exceção: rollback.** O PR de rollback do Hermes, com título `hermes: rollback` e branch
     `hermes/rollback-`, passa. O congelamento serve para não levar mudança nova ao ambiente. O
     rollback devolve o ambiente a um digest que ele já usou e é a correção de emergência que
     se quer justamente num ambiente congelado. Exigir descongelar, voltar e congelar de novo
     atrasaria a correção. Em produção, o rollback continua exigindo a aprovação (PRD001). As
     duas marcas são exigidas juntas, para que um PR comum não escape só pelo título.
     **Atualização:** as marcas são escolha de quem abre o PR, então não bastam. A isenção
     (ENV001 e LIN008) só vale se o PR inteiro for uma volta, conferida no histórico da base:
     cada overlay muda só de imagem, para um par (imagem, digest) que já esteve nele; cada
     `hermes-origem.yaml` é removido ou volta a um conteúdo que já teve; nenhum outro arquivo
     muda. PR de fork nunca é tratado como PR do Hermes.
4. **Documentação fora do hash em todos os targets (v0.20.5 e v0.23.0).** Na pasta de
   qualquer target (e das dependências internas), `docs/`, `mkdocs.yml` e `catalog-info.yaml`
   no topo da pasta ficam fora do hash de conteúdo. Na raiz, continuam fora também `infra/`,
   `.github/`, `.hermes/` e `hermes.yml`. Os mesmos caminhos ficam fora dos commits que
   versionam o target. O target ainda pode ser selecionado pelo plano, e testes e scans rodam,
   mas a imagem vem do cache e a versão não sobe.

**Consequências.**
- A versão depende só do que foi revisado no PR: título e corpo. Para declarar o nível por
  target, escreva o rodapé `Versão:` no corpo do PR, não num commit.
- Repositórios configurados antes da v0.23.0 precisam rodar `hermes setup org --apply` de novo.
- O ENV001 só reprova quando o CI do PR roda depois do congelamento. Quem dispara essa nova
  execução é uma revisão, uma edição do título ou uma atualização da branch. O PR de produção
  sempre passa por isso, porque a aprovação (PRD001) dispara o CI. Já um PR de ambiente
  não produtivo com o check verde de antes do congelamento ainda pode ser mergeado sem nova
  execução. **Atualização (v0.24.0):** com a fila de merge ligada, esse caso fecha: a fila
  reavalia o PR contra a `main` atual, inclusive o ENV001 (ADR 0018).
- `docs/` dentro de `src/` (ou em outra subpasta) continua no hash. Só o topo da pasta do
  target é documentação por convenção.
