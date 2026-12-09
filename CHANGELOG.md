# Changelog do hermes-engine

O que muda **para quem usa o Hermes** em cada versão do engine (tag `hermes/vX.Y.Z`), escrito
para o dev do time, não para quem mantém o engine. Cada versão diz:

- **O que muda para você**: o que você vai ver de diferente no PR, na entrega ou no comando;
- **Precisa fazer algo?**: configuração nova, permissão no caller, regra nova (sempre entra em
  `warn`, ADR 0036);
- **Correções**: o que deixou de dar errado.

A seção de cada versão vira o texto da Release do engine. Uma versão nova chega ao seu
repositório por um PR de bump (`hermes bump`); para voltar atrás, reverta esse PR.

## v0.46.3 (09/12/2026)

### O que muda para você

- **O caminho até produção mostra a implantação que não aconteceu.** Com
  `implantacao.confirmar`, se o CD informa falha (ou não confirma no prazo) depois do merge da
  promoção, o comentário **Caminho até produção** do PR de código mostra o ambiente como `dev ❌`
  (falhou) ou `dev ⚠️` (sem confirmação), as etapas seguintes como `○`, e o próximo passo diz que
  nada segue até a correção. Antes ele mostrava `dev ✅` e "a promoção para homolog abre quando…".
- **A dica do DPL001 e do TBD003 aponta o PR que causou.** Quando a main fica vermelha por uma
  promoção que não implantou, o aviso no PR da promoção e o TBD003 citam os PRs de código que a
  promoção levou (por exemplo, "reverta o PR de código que a promoção levou, #249 (botão Revert do
  GitHub)"). Antes mandavam `git revert <commit da promoção>`, o que deixa a causa na main.
- **Sem tag nem Release quando a imagem de produção é a da última versão.** Se a promoção para
  produção leva a mesma imagem (digest) do Release da última versão do target, por exemplo depois
  de um revert que volta ao conteúdo anterior, não sai tag nem Release novos, como já acontecia
  com a imagem reconstruída. A candidata e o PR de produção avisam isso numa linha.
- O `Deployment` que o `hermes init` e o `hermes novo` geram vem com
  `progressDeadlineSeconds: 300`: com o Liquibase, a falha do rollout aparece em uns 6 minutos, bem
  dentro do prazo de 15 da confirmação.
- **Cluster local sem GitHub App** (`examples/cluster-local`): com `CD_GITHUB_TOKEN`, o `up.sh`
  sobe um relay pequeno (`relay/relay.py`) que recebe o webhook do Argo CD Notifications e posta
  o GitHub Deployment e o estado (`ref` = commit sincronizado, `environment` = `<env>/<target>`).
  O token fica só num Secret do cluster. A App do CD continua sendo o caminho preferido (#141).

### Precisa fazer algo?

- Repositório com banco (Liquibase) e `implantacao.confirmar: true`: ponha
  `progressDeadlineSeconds: 300` no `base/deployment.yaml` de cada target, ou suba
  `implantacao.prazo_minutos` para 20 no `hermes.yml`. Sem isso, a falha do rollout pode chegar
  depois do prazo e o DPL001 sai como "não confirmada no prazo" em vez de "falhou".

### Correções

- **O título do botão *Revert* do GitHub passa no CMT001.** `Revert "fix: …"` (e revert de
  revert) é aceito quando o título de dentro segue Conventional Commits. O PR de bump manda usar
  esse botão, e o CMT001 reprovava. Na versão, ele conta como `revert`: o tipo de dentro não vale
  (reverter um `feat!` não sobe MAJOR), e o target que mudou sobe PATCH. O mesmo título também
  entra com a main vermelha (TBD003), como `fix:` e `revert:`.

## v0.46.2 (09/12/2026)

### O que muda para você

- **Motivos do plano em português simples.** O "por quê" de cada target no plano (no PR, no
  relatório e no portal) deixou de usar jargão. Exemplos: "mudou um arquivo comum a todos os
  targets", "mudou um arquivo comum ao contexto X", "ainda não chegou a dev". Quando um target
  fica fora do plano porque só mudaram os manifestos de implantação dele (`infra/`), o motivo
  diz isso, em vez de "nenhum arquivo alterado". O motivo "depende de X" não mudou.
- A documentação de referência usa os termos oficiais do glossário ("target", "exceto quem abriu
  o PR").

### Precisa fazer algo?

Nada.

### Correções

- **O CLI do Dagger não é mais baixado a cada job quando o runner já o tem.** O SDK Python do
  Dagger ignora o `dagger` do PATH e baixava o CLI de dl.dagger.io em toda execução (um timeout
  nesse download já derrubou um job da fila de merge). Agora, se o runner tem um `dagger` com
  exatamente a versão que o engine fixa e a variável `_EXPERIMENTAL_DAGGER_CLI_BIN` não está
  definida, o engine aponta o SDK para ele. Sem `dagger` no PATH, ou com outra versão, nada muda.

## v0.46.1 (09/12/2026)

### O que muda para você

Nada nos repositórios de produto. No próprio engine:

- **O engine audita o próprio quebra-vidro.** O caller `hermes-quebra-vidro` do engine chama o
  workflow `quebra-vidro.yml` deste repositório por caminho relativo (`uses: ./…`). Nesse caso o
  `engine-ref` não é conferido contra uma tag: workflow e código são o mesmo commit.
- O `Hermes CI` do self-ci do engine, quando passa num PR, também publica o commit status
  `Hermes CI` no head do PR: é o que a auditoria do quebra-vidro lê. Sem ele, todo merge do engine
  abriria uma issue de pós-mortem.

### Correções

- **`hermes novo --apply` não move mais a `main` com `force`.** O repositório novo é criado com
  auto-init (o GitHub grava o `Initial commit`) e o conteúdo gerado entra num commit normal por
  cima dele, com a árvore inteira (o `README.md` do auto-init dá lugar ao do Hermes). Antes, o
  Hermes gravava um commit provisório e trocava a `main` à força; numa org que proíbe force push,
  ficavam dois commits e um aviso. Rodar de novo continua sem duplicar o commit (ADR 0038, adendo
  de 09/12/2026).

### Precisa fazer algo?

Nada. O histórico de um repositório novo passa a ter dois commits (`Initial commit` e
`chore: repositório criado pelo Hermes`).

## v0.46.0 (09/12/2026)

### O que muda para você

- **`hermes setup org` não destrói o que não criou** (org de destino que já tem repositórios):
  - o `.github` recebe as mudanças sempre por PR, nunca direto na branch padrão (só um `.github`
    vazio recebe os arquivos direto). Arquivo no mesmo caminho que não foi gerado pelo Hermes fica
    como está e vira `pendente` ("mescle à mão"). A branch do PR nunca é forçada: com commit de
    outra pessoa no PR aberto, ou branch que sobrou, o Hermes abre outro PR em
    `hermes/governanca-<sha7>`;
  - environments `hermes-governanca` e `hermes-entrega`: revisores e espera que já existam ficam
    (o plano avisa que travam a automação); só sai política de deploy que o Hermes cria;
  - o plano (e o resumo do job `hermes-governanca`) mostra cada escrita com antes → depois:
    variables, ajustes de merge, environments, rulesets e `+N -M linhas` nos arquivos.
- **`governanca.ruleset_org`** (padrão `true`) no `hermes-org.yml`: com `false`, o Hermes não cria
  nem altera o ruleset `hermes-org` do `.github`. Ruleset de outro nome nunca é tocado.

### Precisa fazer algo?

Não. Sem o campo novo, nada muda. Só adicione `ruleset_org` depois que todos os repos usarem um
engine que o conheça.

### Correções

- `hermes setup org` numa org sem o repositório `.github` avisa (`pendente`) em vez de falhar.

## v0.45.1 (09/12/2026)

### Correções

- **Nenhum job do Hermes fixa mais `ubuntu-latest`.** Os jobs `Relatório`, `Comentário` e
  `Hermes CI` do `hermes-ci` (e os workflows `release` e `hermes-liquibase` do engine) passam a
  seguir a variável `HERMES_RUNNER`, como os demais (o `runner:` do `hermes-org.yml`, gravado
  pelo `hermes setup org`). Numa org sem runners hospedados pelo GitHub, o PR ficava parado
  esperando runner nesses jobs. Um repositório pode criar a variável `HERMES_RUNNER` própria para
  sobrescrever a da org.

### Precisa fazer algo?

Nada.

## v0.45.0 (09/12/2026)

### O que muda para você

- **Cada repositório escolhe a própria fila de merge (ADR 0040).** `fila_de_merge: true` ou
  `false` no `hermes.yml` sobrescreve o `governanca.fila_de_merge` da org. Dá para começar sem a
  fila e ligar depois, só trocando o valor num PR: a governança (todo dia, ou o workflow
  `hermes-governanca` do `.github` à mão) aplica no ruleset `hermes-main`. Sem o campo, nada muda.
- **`hermes novo` (portal):** o pedido ganha `fila_de_merge` (opcional), que vai para o
  `hermes.yml` gerado; o resumo da issue diz a escolha.
- **`governanca.fila_de_merge_no_repo`** (padrão `true`) no `hermes-org.yml`: com `false`, vale
  sempre a fila da org e o `fila_de_merge` do `hermes.yml` é ignorado (o passo da governança
  avisa).
- O squash continua obrigatório, com ou sem fila.

### Precisa fazer algo?

Nada. Para escolher a fila num repositório, acrescente `fila_de_merge` ao `hermes.yml` depois
que ele estiver na v0.45.0 (o contrato da versão anterior recusa o campo). Quem aplica o ruleset
é a governança da org: ela também precisa estar na v0.45.0 (`engine.ref` do `hermes-org.yml`);
antes disso, o campo não tem efeito. Para a org manter a
decisão com ela, use `governanca.fila_de_merge_no_repo: false` depois que todos os repositórios
estiverem na v0.45.0.

## v0.44.0 (09/12/2026)

### O que muda para você

- **A imagem leva o nome do repositório (ADR 0039).** Cada target publica em
  `<registry>/<repositório>/<target>` (ex.: `ghcr.io/<org>/loja/loja-api`), sempre fixada por
  digest no ambiente; a de migração, em `<registry>/<repositório>/<target>-banco`. Dois
  repositórios com o mesmo ID de target não disputam mais a mesma imagem.
- **O ID do target só precisa ser único no repositório.** O `hermes novo` deixa de recusar um
  ID que já é pacote de outro repositório da org.
- **`registry` e `HERMES_REGISTRY` são só a raiz do registry.** Não precisam mais servir de
  prefixo para evitar colisão (quem usa `HERMES_REGISTRY` com o nome do repositório no fim pode
  apagar a variable ou voltar para a raiz: com ela, a imagem fica com o nome do repositório duas
  vezes).
- **Overlays antigos seguem funcionando.** A primeira promoção depois da atualização mantém o
  `name` que a base usa (`<registry>/<target>`) e grava a imagem nova em `newName`, com o
  digest. O primeiro overlay de um ambiente (o de produção, por exemplo) usa o nome dos outros
  overlays do target. Rollback e hotfix fazem o mesmo.
- **`hermes init --repositorio`**: o nome do repositório na imagem da base (padrão: o nome da
  pasta).

### Precisa fazer algo?

- **Acesso aos pacotes novos.** No GHCR, cada imagem é um pacote, criado no primeiro push com o
  nome novo. Se o cluster puxa com um token ou pull secret (Argo CD), dê a ele leitura de cada
  pacote novo (`<repositório>/<target>` e `<repositório>/<target>-banco`), como foi feito para os
  antigos. Pacote privado sem esse acesso deixa o pod em `ImagePullBackOff`.
- **Primeiro build reconstrói.** O cache de imagem (`hash-<conteúdo>`) é por nome: o primeiro push
  na `main` depois da atualização constrói cada target de novo, uma vez.
- **Opcional: tirar o `newName`.** No mesmo PR, troque o `image:` da base, o `imagem:` do
  `banco.yaml` (com banco) e o `name` das entradas dos overlays pelo nome novo, e apague o
  `newName`. Não apague os pacotes antigos enquanto um ambiente ou rollback puder usá-los.

## v0.43.4 (09/12/2026)

### O que muda para você

- **O engine pode ser privado ou interno.** Os jobs não baixam mais o engine por
  `git+https` anônimo: cada job faz checkout do engine (no commit do workflow reutilizável) na
  pasta `.hermes-engine` e roda `uvx --from ./.hermes-engine hermes`. O checkout usa o token da
  App Hermes Leitura (só leitura do engine) quando ela está configurada e, sem ela, o
  `GITHUB_TOKEN`, que basta para o engine público: com o engine público, nada muda. O Hermes
  ignora a pasta `.hermes-engine` nos gates e na descoberta de targets.
- **`identidade.icone: ""` tira o ícone dos PRs.** O GitHub não mostra imagem de repositório
  privado; com o engine privado ou interno, use uma URL acessível ou deixe sem ícone.

### Precisa fazer algo?

Só com o engine privado ou interno (veja "Engine privado ou interno" na referência das Apps):

- instale a App Hermes Leitura também no `hermes-engine` (o `hermes apps conferir` passa a
  avisar `leitura: falta instalar em hermes-engine`);
- no `hermes-engine`, *Settings → Actions → General → Access: Accessible from repositories in
  the organization*;
- o caller `hermes-governanca` do `.github` passa a repassar `HERMES_LEITURA_CHAVE` (copie a
  linha do template), e o `hermes-bump` faz checkout do engine com o token da App Governança;
- devs que rodam o `make` dos repositórios do `hermes novo`: `gh auth login && gh auth setup-git`
  uma vez.

## v0.43.3 (09/12/2026)

### O que muda para você

- **Registry padrão vem da org.** Sem a variable `HERMES_REGISTRY`, o `hermes ci` usa o
  `registry` do `hermes-org.yml` e, sem ele, `ghcr.io/<dono do repositório>` (em minúsculas).
  Antes, sem a variable, a imagem era construída mas não publicada, e a entrega não saía.
- **`hermes novo` usa o espelho da org para o banco.** Se o `hermes-org.yml` define
  `banco.imagem_base`, o `hermes.yml` do repositório criado (e o `compose.yaml`) usa esse valor;
  sem ele, continua a `ghcr.io/<dono do engine>/hermes-liquibase:<versão>`.
- **Secret scanning em repositório privado ou interno com GitHub Advanced Security.** O
  `hermes setup org` e o `hermes novo --apply` ligam também a Advanced Security do repositório
  quando a org tem a licença (a API traz o campo `advanced_security`) e ela está desligada: sem
  ela, o GitHub não liga a varredura de segredos nem o bloqueio no push. Em org que usa só o
  Secret Protection, tenta de novo sem o campo. Em plano sem rulesets nem GHAS (GitHub Free), o
  repositório privado continua `pendente`, como na v0.43.2.

### Precisa fazer algo?

- Nada. Numa org nova, confira o `registry` e o `banco.imagem_base` do `hermes-org.yml`.

### Correções

- Repositório de org sem a variable `HERMES_REGISTRY` não fica mais sem publicar imagem.

## v0.43.2 (09/12/2026)

### O que muda para você

- Textos mais diretos onde havia atrito:
  - **waiver**: as regras TBD e DB dizem como pedir ("abra um PR só com o
    `.hermes/waivers.yml`, com dono, motivo e validade"), não só "peça o waiver";
  - **CFG010**: o comando a rodar já vem com a pasta (`kustomize build <pasta>`), sem "exit N",
    e lembra de não editar à mão o overlay gerado pelo Hermes;
  - **DB006**: uma frase ("`root` tem migrações mas não tem imagem de migração: as migrações
    não vão rodar") e o exemplo de `banco.imagem_base`;
  - **GOV001**: "Primeiro hermes.yml do repositório: este PR usa a versão dele mesmo".
- Teams: a promoção manual avisa **"Merge pendente: <ambiente>"** (quem faz: qualquer pessoa com
  escrita); "Aprovação pendente" fica para produção e candidata. O rodapé do card não mostra mais
  o nome interno do evento, e "o autor não conta" virou "qualquer aprovador, exceto quem abriu o
  PR".
- CLI em português: `hermes --ajuda` (ou `-h`/`--help`) descreve todos os comandos, e os erros
  de argumento saem traduzidos. Fora de um clone, `✗ config: esta pasta não é um repositório
  git` (em vez do erro cru do git), e todo erro diz onde ler o código de saída.
- `hermes doctor` não marca mais ✓ no que não tem o que conferir: `· teams: pulado (sem
  caller)`, `· padrão: pulado (sem targets para conferir)`. `hermes ambientes` sem `hermes.yml`
  diz `CFG002` e o que fazer.
- PRs do caminho até produção mais claros: "Chegou à produção" com crase; o comentário do
  caminho mostra `commit <sha>` e a hora da última atualização (em vez de repetir o número do
  PR); a candidata diz "imagens fixadas para <destino>: nada muda até o aceite" e menciona quem
  aceita uma vez só (sem notificação dupla); quem não pode aprovar aparece sempre como "exceto
  quem abriu o PR"; o rollback aponta o guia de liberar da quarentena; SAST e vulnerabilidade
  mandam ver os achados no log do job.
- Vocabulário único em todo texto do Hermes (o mesmo do glossário da documentação): o
  comentário do PR diz **"CI verde"/"CI vermelho"** (não mais "aprovado"/"reprovado", que agora
  é só a aprovação de uma pessoa) e os gates mostram "✅ passou", "❌ falhou" e "🟡 dispensado por
  waiver"; **target** no lugar de "alvo" nas mensagens (os campos `alvos` do hermes.yml não
  mudam); **"exceto quem abriu o PR"** em toda regra de aprovação (PRD001, ACE001, QUA003,
  GOV010, hotfix); **pós-mortem** na issue e no aviso do quebra-vidro.
- **`hermes novo` sem overlay de produção.** O repositório novo nasce com `overlays/dev` e
  `overlays/homolog`; o de `prod` é criado pela primeira promoção para produção, já com o digest.
  Antes, o overlay de prod sem digest fazia qualquer PR que mexesse na base do target reprovar
  com **CFG011** (e o PR que cria um target novo, também).
- **`hermes novo` recusa ID de target cuja imagem já é de outro repositório da org.** O registry
  é um só para a org (`<registry>/<ID>`): antes o repositório era criado e o primeiro build na main
  falhava no push (403). Agora o pedido para antes de criar e diz qual repositório já usa o nome.
- **`hermes novo` avisa quando o repositório privado não terá governança.** Em org no GitHub Free,
  repositório privado não tem rulesets, fila de merge, environments nem secret scanning: o
  resultado do pedido diz isso e o que fazer (tornar público ou subir o plano).
- Skills de IA do repositório gerado (`novo-target`, `nova-migracao`) revisadas num ensaio de ponta
  a ponta: sem `overlays/prod` no target novo, `directories` do Dependabot em vez de uma entrada
  por target, tabelas do `AGENTS.md`/`README.md`, `catalog-info.yaml`, `compose.yaml` e
  `make db-migrate`, porta trocada no código, `make plan` só depois do commit, e o teste local
  da migração sem `make local-up` (só o PostgreSQL).

### Precisa fazer algo?

- Repositório criado pelo `hermes novo` v0.43.0 ou v0.43.1: apague os `overlays/prod` que ainda
  não têm digest (a primeira promoção para prod os recria) e, se o primeiro build na main falhou
  com 403 no push, os IDs dos targets já são imagens de outro repositório: crie a variable
  `HERMES_REGISTRY` no repositório com um prefixo próprio (ex.: `<registry da org>/<repositório>`)
  e aponte para ele as imagens das bases do Kustomize e dos `banco.yaml`.

### Correções

- O comentário do Hermes no PR grande demais para o GitHub não sai mais quebrado: o corte é
  feito por bloco (nunca no meio de um trecho de log recolhido, de uma tabela ou de um bloco de
  código). Saem primeiro as partes recolhidas, do fim para o começo, e um aviso aponta o
  relatório completo no job.
- **Governança diária não para mais por um repositório.** Um repositório privado num plano sem
  rulesets (o GitHub responde 403) derrubava o `hermes setup org` inteiro (código 4), e nenhum
  outro repositório da org era governado. Agora ele vira `pendente` com o motivo e os outros seguem.
- **Primeiro push na main de um repositório do `hermes novo` passa.** O `before` do evento era o
  commit provisório que o `hermes novo` troca pelo commit único, e o CI falhava com "git rev-parse
  falhou" (main vermelha desde o primeiro commit, TBD003). Push cujo `before` sumiu do histórico
  agora vale como primeiro push.
- O marcador de migração (`components/liquibase/versao.yaml`) ganhou o mesmo `securityContext` dos
  Jobs: o Semgrep deixa de apontar dois achados de SAST em todo repositório com banco.

## v0.43.1 (09/12/2026)

### O que muda para você

- Nada de novo: só a correção abaixo.

### Precisa fazer algo?

- No `.github` da org, troque `hermes/v0.43.0` por `hermes/v0.43.1` no caller `hermes-novo-repo.yml`.

### Correções

- **Pedido de repositório volta a rodar.** O workflow `novo-repo` usava o contexto `job` no
  `env` do job de criação, e o GitHub recusava o arquivo inteiro: nenhum pedido era validado.

## v0.43.0 (09/12/2026)

### O que muda para você

- **`hermes novo`: repositório novo pronto para o Hermes e seguro desde o primeiro commit**
  ([ADR 0038](docs/adr/0038-criacao-de-repositorios.md), [referência](docs/referencia/novo.md)).
  É o motor dos botões "Criar monorepo" e "Criar single repo" do portal. A partir de um pedido em
  JSON (`schemas/hermes-novo.schema.json`), o Hermes monta o repositório inteiro:
  - `hermes.yml` (com smoke por target e, se houver banco, `banco.imagem_base` fixada nesta
    versão da `hermes-liquibase`), os callers, os waivers e o `CODEOWNERS` no padrão de monorepo;
  - para cada target: app mínimo (.NET 8, Java 21 ou Angular) com teste, `Dockerfile` (usuário
    não root, imagem base com tag fixa, `HEALTHCHECK` e `/health`), base e overlays do Kustomize
    e, com banco, o changelog Liquibase vazio e o componente `liquibase` (fora de prod até o
    primeiro digest);
  - `Makefile`, `compose.yaml`, Dev Container, `README.md`, `catalog-info.yaml`, ADR 0001,
    Dependabot (com espera de 7 dias para versões novas), `.gitignore` e `.editorconfig`;
  - **skills de IA**: `AGENTS.md` (fonte única: padrão de monorepo, CMT001, TBD, expandir e
    contrair, DB001 a DB005, nada de segredo), `CLAUDE.md` que importa o `AGENTS.md`, as skills
    `novo-target`, `nova-migracao`, `novo-bounded-context` e `revisar-antes-do-pr`, e as
    instruções do Copilot geradas do mesmo texto.
- Sem `--apply`, o comando só valida o pedido e mostra o plano (arquivos, segurança, PR de
  governança), e grava o resumo para a issue do pedido (`--saida-md`). Com `--apply`, cria o
  repositório (privado ou interno), grava um commit só na `main`, liga secret scanning com push
  protection, alertas e correções do Dependabot e merge só por squash, e abre no `.github` o PR
  que acrescenta o repositório a `governanca.repositorios`. Rodar de novo depois de uma falha
  continua de onde parou e nunca sobrescreve um repositório que o Hermes não criou.
- `hermes-schemas validate ARQ novo` valida um pedido.
- **Bloqueios legíveis no celular.** No comentário do PR, cada bloqueio sai em parágrafos
  ("O que aconteceu", "Como corrigir"), e o trecho do log fica recolhido em *Trecho do log*, em
  linhas, num bloco de código. A tabela fica só para os avisos de uma linha.
- **Regra com nome e link.** O ID vem com o nome curto (`TBD001` · branch longa) e, com
  `identidade.documentacao` no `hermes-org.yml`, leva ao catálogo de regras
  (`referencia/regras/#tbd001`). A saída do terminal também mostra o nome.
- **Gates com o nome que você lê no job.** "Segredos: 2 achado(s) em `root`" e "Build e
  testes: o comando terminou com erro em `api`", sem o ID em inglês, "alvo" nem o código de
  saída.
- **Imagem de migração com linha própria.** A tabela de gates mostra "Imagem de migração ·
  `root`" em vez de uma segunda "Build da imagem · `root`".
- **PR da candidata com a etiqueta real** (`v0.4.0-rc.10`, ou `rc.10` sem versão), não
  `vX.Y.Z-rc.10`.
- **Falha só de infraestrutura** abre com "Falha de infraestrutura, não é o seu código" e diz
  para usar *Re-run failed jobs*.
- O cabeçalho diz "segurança **wood** (bloqueia)" em vez de "nível wood · modo block"; o plano
  some quando nada foi selecionado (PR de promoção), e a coluna Imagem some quando não há o que
  mostrar.
- "Como corrigir" mais claro nos gates de segredos (revogue onde foi criado), licenças (exceção
  ao time jurídico) e SBOM (em geral, rode de novo).
- **Doc de migrações de banco** ([docs/referencia/banco.md](docs/referencia/banco.md)): um
  PreSync que falhou roda de novo a cada commit na `main` (a Application fica `OutOfSync` e cada
  commit é uma revisão nova), segurando a sincronização até o prazo do Job a cada vez; como
  mitigar. E por que o PR que liga o banco ainda mostra DB006.

- **Pedido de repositório por issue no `.github`**
  ([ADR 0038, §3](docs/adr/0038-criacao-de-repositorios.md), [referência](docs/referencia/novo.md#pedido-por-issue-hermes-novo-pedido)).
  O portal abre a issue `hermes: criar <nome>` com o pedido (qualquer membro da org pode); o
  Hermes publica o plano na issue (ou o erro, com a etiqueta `invalido`), um admin da plataforma
  que não seja quem pediu comenta `/aprovar` (ou `/recusar <motivo>`) e o Hermes cria o
  repositório com a App Hermes Governança, fecha a issue com `pronto` e deixa os links do
  repositório e do PR de governança. Quem pediu é sempre o autor da issue.

### Precisa fazer algo?

- **`hermes novo`**: nada a fazer nos repositórios existentes. O `hermes novo --apply` usa
  como `GH_TOKEN` o token da App Hermes Governança, que já tem `administration: write`; o PAT só
  como reserva, se a org permitir (`governanca.permitir_pat`).
- **Admins da org:** para ligar o pedido por issue, rode o `hermes setup org` com o `engine.ref`
  nesta versão (ou a governança diária faz isso): ele instala o caller
  `.github/workflows/hermes-novo-repo.yml` no `.github` e cria as etiquetas `hermes-novo-repo`,
  `aprovado`, `criando`, `pronto`, `recusado` e `invalido`. Confira `administradores` no
  `hermes-org.yml` (quem aprova) e o environment `hermes-governanca` com a chave da App.
- **Quem usa migrações de banco**: copie de novo `components/liquibase/` do engine para
  `infra/kubernetes/components/liquibase/` (entra o `versao.yaml`). Com a cópia antiga, o render
  de produção avisa com **DB007** (`warn`). Ver [docs/referencia/banco.md](docs/referencia/banco.md).

### Correções

- **A migração roda mesmo quando só ela muda.** O Argo CD só sincroniza quando um recurso
  acompanhado muda, e os Jobs de migração são hooks, fora da comparação: uma promoção que só
  trocava o digest de `<target>-banco` (a aplicação igual, como num revert com a imagem do
  cache) e o PR que incluía o componente num overlay deixavam a Application `Synced`, e a
  migração não rodava sem uma sincronização manual. O componente `liquibase` agora traz o
  marcador `<target>-banco-versao`, um `PodTemplate` inerte com o digest da migração: digest
  novo, ou o componente recém-incluído, deixa a Application `OutOfSync` e a sincronização roda os
  Jobs, sem reiniciar a aplicação. Promoção, candidata, hotfix e rollback não mudam, e o
  `hermes novo` já gera o componente com o marcador.

## v0.42.1 (08/12/2026)

### O que muda para você

- Nada de novo no PR: só as correções abaixo.

### Precisa fazer algo?

- **Quem publica a `hermes-liquibase`**: depois da primeira publicação, torne o pacote público
  ou dê leitura aos repositórios que usam banco (*Package settings → Manage Actions access*). O
  GHCR cria o pacote privado, e o build de cada repositório baixa a base com o `GITHUB_TOKEN`
  dele: sem acesso, a imagem de migração falha com `403 Forbidden` (**BLD001**). Ver
  [docs/referencia/banco.md](docs/referencia/banco.md).

### Correções

- **O merge que liga o banco já constrói a imagem de migração.** No push na `main`, o Hermes lia
  o `hermes.yml` do commit anterior: o commit que acrescentava `banco.imagem_base` saía sem
  `<target>-banco` (e com DB006), e a promoção levava só a aplicação até o próximo push do
  target. Agora vale o `hermes.yml` do commit empurrado, que já foi revisado (no PR e na fila de
  merge continua valendo o da base).
- **BLD001 da imagem de migração explica o `403`**: o aviso diz como dar ao repositório acesso
  de leitura ao pacote da `hermes-liquibase`.
- **`hermes org simular` mostra o quebra-vidro.** Ligar `governanca.quebra_vidro` dá ao time
  bypass no ruleset de cada repositório governado, e a simulação dizia "igual" para todos. Agora
  cada repositório governado aparece como "muda", com a linha
  `quebra-vidro (bypass do ruleset): (vazio) → <time>`.
- **Sem a linha `(vazio) → (vazio)`** na lista de campos que mudam, quando um mapa vazio (como
  `hermes.aneis`) passa a ter campos: só os campos de dentro aparecem.

## v0.42.0 (08/12/2026)

### O que muda para você

- **A imagem de migração anda com a aplicação** ([ADR 0037](docs/adr/0037-migracoes-de-banco-no-argo.md)).
  Target com a pasta `infra/database/liquibase/<target>/` (e `banco.modo` diferente de
  `desligado`) ganha a imagem `<registry>/<target>-banco`: a `banco.imagem_base` mais a pasta do
  target, com o changelog e a versão dentro. No PR, o job `build` só constrói (erro aparece como
  **BLD001**, com um Dockerfile equivalente para reproduzir); no push na `main`, publica e assina
  como a imagem da aplicação.
- **A promoção leva os dois digests.** O overlay de cada ambiente passa a ter duas entradas em
  `images:` (aplicação e `<target>-banco`). Promoção, candidata, produção, hotfix e rollback
  copiam as duas; a primeira promoção depois do primeiro build com banco **cria** a entrada da
  imagem de migração. O rollback volta os dois digests (o banco não volta: a migração antiga roda
  `update` num banco que já tem tudo dela, e nada acontece).
- **Mudar só a migração é versão nova** do target: a pasta entra no hash de conteúdo e na versão
  (sobe pelo menos PATCH) e seleciona o target no plano. Na primeira execução com esta versão,
  os targets que já têm migrações ganham um hash novo e reconstroem a imagem uma vez.
- **Versões novas do Hermes chegam por PR, em anéis** ([ADR 0036](docs/adr/0036-ciclo-de-vida-e-operacao.md)).
  Um robô abre no seu repositório o PR `chore(hermes): engine hermes/vA → hermes/vB` quando o
  anel dele chega: anel 0 (sandboxes) no dia da Release, anel 1 (times voluntários) 3 dias úteis
  depois, anel 2 (todos) 5 dias úteis depois do anel 1. O PR roda o seu CI com a versão nova e
  só troca as linhas da versão. Para voltar atrás, reverta o PR.
- **Migrações de banco (Liquibase) checadas no PR** ([ADR 0037](docs/adr/0037-migracoes-de-banco-no-argo.md)).
  Se o target tem a pasta `infra/database/liquibase/<target>/`, o job `politica` revisa os
  changelogs que o PR mudou e avisa (⚠, não reprova):
  - **DB001**: changeSet que já existia foi alterado (o checksum muda e o Liquibase recusa);
  - **DB002**: changeSet novo sem rollback;
  - **DB003**: mudança destrutiva (`DROP`, `TRUNCATE`, `dropColumn`…) fora do label `pos`;
  - **DB004**: `include`/`sqlFile` de fora da pasta do target;
  - **DB005**: changelog que não dá para ler (XML/YAML/JSON inválido).
- **Imagem `hermes-liquibase`**, publicada a cada versão do engine, e o componente Kustomize
  `components/liquibase` para o Argo CD rodar as migrações antes da aplicação (Job `PreSync`).
  Ver [docs/referencia/banco.md](docs/referencia/banco.md).
- **Quebra-vidro** ([ADR 0036](docs/adr/0036-ciclo-de-vida-e-operacao.md)): com
  `governanca.quebra_vidro`, um time da org pode entrar na `main` sem PR numa emergência (único
  bypass do ruleset); cada commit assim ganha uma issue de pós-morte e um aviso no Teams
  (`hermes quebra-vidro`). Ver [docs/referencia/quebra-vidro.md](docs/referencia/quebra-vidro.md).
- **`hermes org simular`**: antes de mudar o `hermes-org.yml`, mostra em cada repositório da org
  quem ficaria vermelho, quem muda de comportamento e o que afrouxa ou aperta; o PR do `.github`
  ganha esse comentário.
- **Release do engine com este changelog**: cada tag `hermes/vX.Y.Z` ganha uma Release, e o PR de
  bump aponta para ela.

### Precisa fazer algo?

- **Para ter a imagem de migração**, defina `banco.imagem_base` no `hermes-org.yml` (ou no
  `hermes.yml`), por exemplo `ghcr.io/acme/hermes-liquibase:0.42.0` ou um espelho que o cluster
  alcança. Sem ela, o PR avisa com **DB006** (⚠) e a promoção leva só a aplicação.
- Em produção, inclua o componente `liquibase` no overlay só depois que a promoção trouxer o
  digest da imagem de migração: antes disso, o render reprova com **CFG011**.
- **Nada para continuar como está.** As regras DB entram em `warn`; o `banco.modo` padrão é
  `plano` (mostra o que faria, não aplica).
- Para justificar um aviso DB, use os waivers `changeset-alterado`, `sem-rollback`,
  `destrutivo` ou `fora-da-pasta` no `.hermes/waivers.yml`.
- **Time de plataforma**: os blocos novos do `hermes-org.yml` (`hermes:` dos anéis e `banco:`)
  só podem ser publicados depois que **todos** os repositórios usarem um engine que os conheça
  (o contrato é estrito: um engine antigo recusa a chave nova). Afrouxar `banco.regras` num PR
  pede um aprovador da org (GOV010).

### Correções

- Nenhuma.

## v0.41.0 (08/12/2026)

### O que muda para você

- **Trunk-based cobrado no PR** ([ADR 0035](docs/adr/0035-garantias-trunk-based.md)). Três
  avisos novos no comentário do PR para a `main`:
  - **TBD001** branch longa: o commit mais antigo do PR tem mais de 3 dias;
  - **TBD002** PR grande: mais de 400 linhas mudadas (sem lockfiles e gerados);
  - **TBD003** main vermelha: o último `Hermes CI` da `main` falhou e o seu PR não é `fix:` nem
    `revert:`.
- **Métricas DORA**: `hermes metricas` mostra lead time, entregas por semana, taxa de falha e
  MTTR. O job `métricas` roda em cada push na `main`, em paralelo à entrega e sem afetar o
  veredito.
- O aviso de falha na `main` no Teams diz o commit e o `git revert <sha>` que destrava.

### Precisa fazer algo?

- **Não.** As três regras entram em `warn` (⚠, não reprovam). A org passa a bloquear quando
  decidir (`trunk.modo: block`, `trunk.main_vermelha: block` no `hermes-org.yml`).
- Para um caso planejado (ex.: migração grande), use os waivers `branch-longa`, `pr-grande` ou
  `main-vermelha`.
- O caller não muda: a permissão `statuses: write` que ele já tem cobre a leitura nova.

### Correções

- Nenhuma.

## v0.40.0 (08/12/2026)

### O que muda para você

- **Promoção legível** ([ADR 0034](docs/adr/0034-promocao-legivel.md)). O seu PR de código ganha
  um comentário com o caminho até produção (`código ✅ → dev ✅ → homolog ⏳ (#212) → candidata ○ →
  prod ○`), a versão de cada target e quem precisa agir agora.
- Os PRs de promoção dizem a etapa e a versão no título (`· etapa 3/5 · loja-api 1.3.2 → 1.4.0`)
  e, no corpo, quem aprova, o que acontece depois do merge e como voltar atrás.
- Comando novo `hermes ambientes`: em que versão cada target está em cada ambiente e que PRs
  esperam alguém.

### Precisa fazer algo?

- Não.

### Correções

- Nenhuma.

## v0.39.0 (08/12/2026)

### O que muda para você

- **Versão é conteúdo, imagem é digest** ([ADR 0033](docs/adr/0033-versao-e-conteudo.md)).
  Mudou arquivo do target (até um `Dockerfile` num PR `chore:`): a versão sobe pelo menos PATCH.
- Imagem só reconstruída (mesmo conteúdo) não gera tag nem Release nova. Conteúdo diferente com a
  versão já usada vai para a próxima versão livre, com tag e Release próprias.
- As tags ficam só `vX.Y.Z-rc.N` e `vX.Y.Z` para pessoas (mais `sha-…` e `hash-…` internas).
  Saem `+build.N` (da v0.37.0), `vX.Y.Z_build.N` e `X.Y.Z-build.<run>.<sha7>`.
- O aviso **REL003** só aparece quando o conteúdo é de fato diferente.

### Precisa fazer algo?

- Só se algo seu lia as etiquetas `+build`/`-build` das imagens ou das tags: passe a usar
  `vX.Y.Z` ou o digest.

### Correções

- Mudança só de build (ex.: `Dockerfile` com `chore:`) não chega mais a produção com a mesma
  versão de outro conteúdo.

## v0.38.2 (08/12/2026)

### O que muda para você

- Nada novo; é a correção abaixo. **Use esta no lugar da v0.38.0 e da v0.38.1.**

### Precisa fazer algo?

- Não.

### Correções

- No nível `wood`, o push na `main` ficava vermelho sem entregar: `assinar` e `entrega` eram
  pulados porque os gates desligados (SAST, SCA, SBOM) também eram.

## v0.38.1 (07/12/2026)

### O que muda para você

- Mesmo conteúdo da v0.38.0, com a tag certa.

### Precisa fazer algo?

- Não use a v0.38.0. Prefira a v0.38.2.

### Correções

- A tag `hermes/v0.38.0` saiu anotada, e com ela todo job falhava (o `uvx` não achava o engine).
  Esta sai como tag leve.

## v0.38.0 (07/12/2026)

> **Não use esta versão.** A tag saiu anotada e todo job falha. Use a v0.38.2.

### O que muda para você

- **Um job por gate** ([ADR 0032](docs/adr/0032-um-job-por-gate.md)): Política, Segredos, SAST,
  Vulnerabilidades, Licenças, SBOM, Build e testes e Assinatura aparecem cada um no seu job, com
  o log inteiro e anotações na linha do arquivo no PR.
- O status `Hermes CI` diz o gate e a regra que falharam (`1 gate falhou: Segredos (SEC001)`).
  Quando só falta aprovação, ele fica `pending` em vez de vermelho.
- No PR, a imagem é construída mesmo com outro gate vermelho (sem publicar).
- O comentário do PR separa o que é problema de infraestrutura (tente de novo; não é o seu código)
  e mostra o tempo de cada gate.

### Precisa fazer algo?

- Não. O caller e o check obrigatório (`Hermes CI`) não mudam.

### Correções

- Nenhuma.

## v0.37.0 (05/12/2026)

### O que muda para você

- Imagem reconstruída sem mudar a versão (só `chore:`) passou a ganhar tag `+build.N` e Release
  própria ao chegar a produção. A v0.39.0 trocou isso por "versão é conteúdo".

### Precisa fazer algo?

- Não.

### Correções

- Reconstrução sem mudança de versão não vai mais a produção sem tag nem Release.

## v0.36.0 (04/12/2026)

### O que muda para você

- **Aviso REL003** na candidata e no PR de produção: o target vai para produção com uma versão
  que já foi liberada com outro conteúdo, e por isso sai sem tag nem Release. O aviso diz como
  gerar versão nova (`fix:` ou `feat:` no próximo PR).
- As actions dos workflows do engine rodam em Node 24.

### Precisa fazer algo?

- Não.

### Correções

- Branches `hermes/*` de PRs fechados sem merge não se acumulam mais: a entrega as apaga.

## Versões anteriores

Até a v0.35.0 não havia changelog: veja os ADRs em [docs/adr](docs/adr/README.md) e o histórico
das tags `hermes/v*`.
