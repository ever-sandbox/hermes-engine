# 0021 — Build da imagem sem publicar no PR

**Contexto.** No PR, o Hermes rodava os testes dos targets afetados, mas só construía a imagem
no push da main. Um Dockerfile quebrado (um `COPY` de arquivo que não existe, uma imagem base
errada) passava no PR e só aparecia depois do merge, com a main já quebrada para publicar.

**Decisão.**
- **Novo gate `build`.** Em evento não confiável (`pull_request`, `merge_group` e também
  sem base, como `workflow_dispatch`), cada target afetado que tem Dockerfile tem a imagem
  **construída sem publicar**: sem login no registry, sem push, sem tag e sem assinatura.
  Targets sem Dockerfile (bibliotecas) ficam de fora.
- **O mesmo build da publicação.** O build sem publicar e o da main usam a mesma função do
  adapter (`ContainerRunner._image`): mesmo Dockerfile, mesmo contexto (raiz do repo), mesmos
  argumentos. Publicar é esse build mais o push.
- **Ordem.** Roda depois dos testes e só se nada bloqueou antes, como a publicação. Targets da
  mesma onda constroem em paralelo; a onda seguinte espera a anterior.
- **Falha vira `BLD001`.** O achado diz o target, o fim do erro e como reproduzir na raiz do
  repo: `docker build -f <alvo>/Dockerfile .`. Não é dispensável por waiver: imagem quebrada
  não pode ser implantada.
- **Exigência.** O gate bloqueia em todos os níveis (wood a gold). Como os demais gates, segue o
  `seguranca.modo` da adoção: em `warn` vira aviso e em `observe` só informa.
- **Push na main não muda.** Lá o Hermes procura `hash-<conteúdo>` no registry (ADR 0014) e, se
  não achar, constrói, publica, etiqueta e assina, como antes. Não há build extra.

**Consequências.**
- Dockerfile quebrado reprova o PR, antes do merge.
- O PR fica mais lento: soma, por onda, o tempo do build mais lento entre os targets com imagem.
  Sem cache de camadas entre execuções, conte de 1 a 5 minutos por onda com imagem.
- O relatório ganha o gate `build` ("Build da imagem (sem publicar)") e o enum `Gate` do
  `hermes-report.json` ganha o valor `build` (mudança compatível: só acrescenta).

**Atualização: infraestrutura não é erro do dev.** Só viram `BLD001` as falhas do próprio
Dockerfile (comando que saiu com erro, arquivo ou imagem base que não existe, sintaxe). Rede,
registry ou Dagger fora do ar viram `INF001`, com código de saída 4 e o gate em `error`. Vale para
todos os gates em contêiner, para o `config-validacao` e para a publicação na main, que para na
primeira falha e mantém no relatório o que já publicou. O `hermes-report.json` é gravado mesmo
quando a avaliação aborta (Dagger, git, API do GitHub ou configuração inválida), sem traceback.
Registry que não responde à consulta de `hash-<conteúdo>` não conta como imagem ausente.
Falha de rede **dentro** de um comando do build (por exemplo, `npm ci` sem rede) ainda é vista como
falha do comando.
