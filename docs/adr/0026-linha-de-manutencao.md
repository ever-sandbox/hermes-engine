# 0026 — Linha de manutenção `release/X.Y`

**Contexto.** O hotfix (ADR 0020) sai da `main` e leva junto o que já entrou nela e ainda não foi
liberado no mesmo target. Falta um jeito de corrigir **só** a versão que está em produção. Regras
do padrão: *upstream first* (a correção entra antes na `main`) e só PATCH na linha.

Uma branch a mais com direito de publicar imagem é uma porta nova. O desenho abaixo não confia
em checks antigos: cada etapa refaz a verificação inteira, e quem governa é sempre a `main`.

**Decisão.** Desligada por padrão. Liga com `ciclo.linhas_de_manutencao: true` no `hermes.yml` da
`main` ou com o padrão da org `governanca.linhas_de_manutencao` (o repo sobrescreve nos dois
sentidos). Exige o hotfix ligado.

1. **Nome e nascimento.** `release/<alvo>/X.Y` no monorepo e `release/X.Y` para o target na raiz:
   as versões são por target, então a linha também é. Nasce do commit de uma tag liberada:

   ```bash
   git push origin 'api/v1.2.3^{commit}:refs/heads/release/api/1.2'
   ```

   O engine confere (**LIN001/LIN002**): o ponto em que a linha se separa da `main` tem uma tag
   `<alvo>/vX.Y.*`; a última tag da série está na linha; não há commit de merge; e **todo** commit
   a mais entrou por um PR para ela.
2. **Só correção, e upstream first.** A mudança é um PR de cherry-pick. O corpo do PR (que vira o
   corpo do squash) traz a linha que o `git cherry-pick -x` escreve:
   `(cherry picked from commit <sha>)`. O engine confere por código:
   - **LIN003:** título, corpo e o commit da `main` são PATCH. `feat` na `main` não vira `fix` na
     linha, nem com rodapé `Versao:`.
   - **LIN004:** o commit citado está na `main` e ainda não está na linha.
   - **LIN005:** só mudam arquivos do target (ou das dependências internas dele) que o commit da
     `main` também mudou. `infra/` e `.hermes/hotfix/` nunca mudam na linha.
   - **LIN010** (aviso): o diff não é igual ao da `main` (conflito adaptado à mão).
   - **HOT002 a HOT005:** quem abre o PR é um declarante de hotfix, com incidente no título e sem
     pós-mortem vencido, pela política da `main`.
3. **A `main` governa (ADR 0003).** Num PR ou push da linha, nível, modo, waivers, hotfix,
   aprovadores e modo dev vêm da ponta da `main`; o `hermes.yml` da linha não decide nada. Além
   disso, **LIN006** exige `hermes.yml`, `.github/`, `.hermes/waivers.yml` e CODEOWNERS **iguais**
   aos da `main` no PR, e a mesma versão do engine (o CODEOWNERS e o caller valem pela base do PR,
   por isso não basta ignorá-los). Para atualizar, no mesmo PR:
   `git checkout origin/main -- hermes.yml .github .hermes/waivers.yml`.
4. **Proteção obrigatória.** `hermes setup org` cria o ruleset `hermes-linhas` em `release/**`
   quando a função está ligada: as regras da `main`, sem bypass, branch em dia (o GitHub não
   aceita fila de merge com curinga) e **dois** checks: `Hermes CI` e `Hermes Linha`. O segundo só
   é publicado por um engine que conhece as linhas: o caller antigo que veio com a tag não
   libera merge (falha fechada). **LIN007** lê as regras ativas na API e recusa PR, publicação e
   entrega se a linha tiver menos proteção que a `main`.
5. **Confiança do push.** `trusted` não muda: continua só da branch padrão, e só ela abre
   promoção, candidata e Release. O push da linha ganha **uma** permissão, publicar a imagem **do
   target da linha**, e só se o passo `hermes ci` acabou de verificar LIN001, LIN002 a LIN005 de
   cada commit, e LIN007. A imagem não lê nem grava o cache por conteúdo (`hash-`): nada da linha
   vira imagem da `main`.
6. **Versão.** Base = maior tag da **mesma série** X.Y (nunca a maior global), +1 PATCH. Na `main`,
   com as linhas ligadas: a base são só as tags do histórico dela, e uma série que tem linha (ou
   tag de linha) não recebe mais PATCH da `main`: o `fix` vira o MINOR seguinte.
7. **Entrega.** Reaproveita o PR urgente do hotfix: o push da linha abre, **para a `main`**,
   `hermes: hotfix <N> para <prod>` com o overlay, a origem e o registro `.hermes/hotfix/<N>.yml`
   (campos novos `linha` e `upstream`). Aprovação de hotfix (HOT006), pós-mortem, smoke, tags,
   Release e rollback seguem iguais. No PR, o **HOT008** refaz a verificação da linha contra a
   base e confere versão, commit, upstream, PR de origem e arquivo de origem. PR urgente mais
   novo da mesma linha fecha o anterior.
8. **Sem rebaixamento silencioso (LIN008).** Recusa explícita, na abertura e no PR, se a produção:
   - está em versão maior, de outra série, desconhecida ou igual;
   - roda um commit que não é o de nascimento nem um commit da linha. É isso que garante que nada
     da `main` não liberado vai junto, mesmo que alguém mova uma tag.

   No sentido contrário, um PR de produção da `main` é recusado se o build não contém a correção
   que a linha já levou, ou se usa uma versão da série da linha. Rollback do Hermes passa (é
   escolha explícita, com PRD001).

**Alternativas descartadas.**
- *Tratar `release/**` como push confiável:* daria à linha promoção, candidata e cache da `main`.
- *Overlays na linha:* dois lugares dizendo o que está em produção. Ficam só na `main`.
- *Ler a política da linha e comparar com a da `main`:* "não afrouxa" precisa de uma ordem para
  cada campo. Igualdade é mais simples e não tem brecha.
- *Comparar só o diff (patch-id):* recusaria todo cherry-pick com conflito. Virou aviso.

**Consequências.**
- A correção chega à produção com três PRs: `main`, linha e urgente. Na `main`, use branch `fix/`
  (a `hotfix/` abriria também o PR urgente da `main`).
- Ligar no `hermes-org.yml` só depois que todos os repos usarem um engine que conheça o campo
  (contrato estrito). O caller precisa de `push: branches: [main, 'release/**']` (LIN009 avisa).
- Antes de ligar, confira se o repo já usa `release/...` para outra coisa: com a função ligada,
  nome fora do formato é recusado.

**Limitações (recusadas, não meio feitas).**
- **Versão em suporte fora de produção:** a linha aceita a correção e publica a imagem
  (`X.Y.Z-build.N.sha7`), mas não há PR, tag nem Release: sem ambiente, não há quem aprove.
- **Produção depois de rollback para antes do nascimento da linha**, ou já entregue de um commit
  sem tag: recusada (LIN008). Entregue pela `main`.
- **Correção que depende de arquivo fora do target** (`Directory.Build.props`, raiz do bounded
  context) ou de commit da `main` que também pede `feat`: recusada.
- **Série que avançou pela `main`** depois do nascimento: a linha para (LIN002).
- **Linha nascida errada:** o ruleset impede apagar ou forçar; só a plataforma desfaz.
- **Sem conta de bot**, como no ADR 0020: quem escreve no repo consegue forjar um commit status,
  na linha e na `main`. Na linha, o histórico é reconferido no push e no PR urgente. Quem pode
  burlar rulesets (`bypass_actors`) não aparece na API `/rules/branches`; o `setup org` grava
  sempre vazio.
- O digest não tem ligação criptográfica com o commit da linha (HOT008, aprovação e SIG002).
- Só o primeiro ambiente de produção recebe a linha, como no hotfix.

**Atualização.** Com as linhas desligadas, PR ou push em `release/**` é avaliado como antes, mas
não publica mais o status `Hermes CI` (ADR 0006).

**Atualização ([ADR 0028](0028-entrega-reconciliada.md)).** A linha não retoma targets. Digest em
quarentena na produção é barrado no PR urgente dela (QUA001).
