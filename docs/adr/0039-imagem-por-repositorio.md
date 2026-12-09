# 0039 — Imagem com o nome do repositório

**Status.** Aceito (09/12). Em vigor desde a v0.44.0. Substitui a parte de nome da ADR 0015.

**Contexto.** Desde a ADR 0015 a imagem de um target é `<registry>/<target>`: o ID do target é o
nome do pacote no registry da org inteira. Dois repositórios com o mesmo ID (um `api` em cada
produto) disputavam o mesmo pacote: o segundo levava `403` no push ou, pior, misturava as imagens
dos dois. Para contornar, o `hermes novo` recusava um ID cujo pacote já era de outro
repositório e alguns repositórios usavam a variable `HERMES_REGISTRY` como prefixo próprio.

**Decisão.**

1. A imagem de cada target é `<registry>/<repositório>/<target>:<tag>`, sempre fixada por digest
   no ambiente (ex.: `ghcr.io/<org>/loja/loja-api@sha256:...`). `<repositório>` é o nome do
   repositório no GitHub (sem o dono), em minúsculas. A imagem de migração (ADR 0037) é
   `<registry>/<repositório>/<target>-banco`.
2. O ID do target só precisa ser único **no repositório**. O `hermes novo` deixa de consultar os
   pacotes da org.
3. `registry` (no `hermes-org.yml`) e a variable `HERMES_REGISTRY` continuam sendo a **raiz** do
   registry; não servem mais para evitar colisão.
4. **Transição sem mexer na base.** O Kustomize troca a imagem pelo `name` da entrada de
   `images:`, que precisa ser o nome que a base usa. A promoção (e o rollback e o hotfix) mantém
   o `name` da entrada que o overlay já tem e grava a imagem nova em `newName`:

   ```yaml
   images:
     - name: ghcr.io/<org>/loja-api          # o nome da base (até a v0.43)
       newName: ghcr.io/<org>/loja/loja-api  # a imagem publicada (v0.44)
       digest: sha256:...
   ```

   Overlay sem a entrada (o primeiro de produção, por exemplo) usa o `name` de outro overlay do
   mesmo target; sem nenhum, o nome da própria imagem (repositório novo). O Hermes lê a imagem
   pelo `newName` (ou pelo `name`, sem ele) na assinatura, no cache, na quarentena e no rollback.

**Consequências.**

- Repositórios já implantados não precisam de PR: a próxima promoção grava `newName`. O render
  de produção (CFG011) continua conferindo que a imagem que roda está no registry da org e tem
  digest.
- Para tirar o `newName` (opcional), troque no mesmo PR o `image:` da base e o `name` das
  entradas dos overlays pelo nome novo (e o `imagem:` do `banco.yaml`, com banco).
- O primeiro build depois da atualização publica num pacote novo: não há imagem no cache
  (`hash-<conteúdo>`) com o nome novo, então o target é construído de novo uma vez.
- No GHCR, cada imagem é um pacote (`<repositório>/<target>`), criado no primeiro push e ligado
  ao repositório que publicou. Visibilidade e acesso valem **por pacote**: o pull secret do Argo
  CD (ou o token do cluster) precisa ler cada pacote novo, como já precisava para os antigos.
- Os pacotes antigos (`<registry>/<target>`) seguem guardando os digests de antes. Não os apague
  enquanto um ambiente ou um rollback puder apontar para eles.
