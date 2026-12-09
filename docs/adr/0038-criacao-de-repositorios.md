# 0038 — Criação de repositórios pelo Hermes

**Status.** Aceito (09/12). O comando `hermes novo` e o fluxo de pedido e aceite por issue no
`.github` (§3, workflow `novo-repo.yml`) estão em vigor desde a v0.43.0.

**Contexto.** Hoje um repositório entra no Hermes em três tempos: alguém cria o repositório à
mão, roda `hermes init` (que gera `hermes.yml`, callers, waivers e a base do Kustomize) e pede a
um admin que o acrescente a `governanca.repositorios`. Entre o primeiro e o último passo, o
repositório existe sem ruleset, sem push protection e sem CODEOWNERS, e o que ele tem (overlays,
Dockerfile, banco, regras para assistentes de IA) depende de quem o montou. A política
GOV-ORG-003 da org pede o contrário: repositório criado por template oficial, já com times,
CODEOWNERS e rulesets. E o portal precisa de dois botões, "Criar monorepo" e "Criar single repo",
que qualquer membro pode usar, mas que só valem com o aceite de um admin.

**Decisão.**

## 1. Um comando, um contrato

`hermes novo --spec novo.json --org ORG [--apply]` cria o repositório inteiro a partir de um
pedido em JSON, validado pelo contrato `hermes-novo.schema.json`
(`contracts/new_repo.py`). O contrato é o acordo com o portal: mudar um campo é mudança de
contrato, com o mesmo rigor do `hermes.yml`.

- **Sem `--apply`**, nada é escrito: o comando valida o pedido, monta a árvore em memória,
  confere e mostra o plano (arquivos, o que fica protegido, o PR de governança). É o que roda no
  pedido.
- **Com `--apply`**, cria. É o que roda depois do aceite.

## 2. O repositório nasce seguro e completo

**Completo.** A árvore é montada em memória (`services/new_repo*.py`), a partir de templates
versionados com o engine:

- o que o `hermes init` já gera (reaproveitado, não copiado);
- overlays por ambiente, CODEOWNERS do padrão de monorepo, app mínimo com teste e `Dockerfile`
  por stack, Kustomize, banco (ADR 0037), `Makefile`, Compose, Dev Container, Dependabot,
  catálogo e ADR 0001;
- **skills de IA**: `AGENTS.md` como fonte única, `CLAUDE.md` que o importa, skills do Claude
  Code e instruções do Copilot geradas dos mesmos fragmentos, para que um agente acrescente
  targets e migrações sem fugir do padrão.

Antes de qualquer escrita, a árvore passa pelas mesmas conferências que o CI do repositório
novo faria: `hermes.yml` contra o contrato, targets descobertos iguais aos pedidos e base do
Kustomize de todo target implantável. Um pedido que geraria um repositório vermelho é recusado
antes de existir.

**Seguro desde o primeiro commit.** O `--apply` liga, na criação e sem esperar o aceite: merge
só por squash, secret scanning com push protection, alertas e correções do Dependabot. O
repositório é privado ou interno (público não é oferecido) e o conteúdo entra num commit só,
feito pela App Hermes Governança, por cima do commit inicial do GitHub (auto-init), sem `force`
(adendo de 09/12/2026).

**Idempotente.** Rodar de novo continua de onde parou e nunca sobrescreve o que o Hermes não
criou.

## 3. Pedido e aceite por issue

A issue vem primeiro: o portal **abre a issue** no `.github`, e o workflow do `.github` faz o
resto. Qualquer membro da org abre issue no `.github`; disparar um workflow
(`workflow_dispatch`) exigiria escrita no repositório, que um dev comum não tem.

1. **Pedido.** O portal abre a issue `hermes: criar <nome>` com o token de quem pediu (as mesmas
   proteções da promoção: CSRF, limite de taxa e auditoria). O corpo tem um resumo para humanos
   e o pedido num bloco ```json. A etiqueta `hermes-novo-repo` vai junto quando quem pede pode
   etiquetar; quando não pode (sem triagem no `.github`), o workflow a põe pelo título.
2. **Plano.** O workflow `hermes-novo-repo` (caller do `novo-repo.yml` reutilizável, instalado
   pelo `hermes setup org`) roda a cada issue aberta ou editada: lê o pedido do arquivo do evento
   (nada do corpo passa por expressão de shell), **troca `pedido_por` pelo autor da issue** (o
   campo do corpo qualquer um escreve), valida contra o contrato, monta a árvore e publica o
   plano num comentário. Pedido inválido recebe o erro e a etiqueta `invalido`; a edição que o
   corrige tira a etiqueta.
3. **Aceite.** Um admin da plataforma (lista `administradores` do `hermes-org.yml`: login ou
   `<org>*<time>`, este lido com a App Hermes Leitura) comenta `/aprovar`. Quatro olhos: quem
   aprova não pode ser o autor da issue. `/recusar <motivo>` põe `recusado` e fecha a issue.
   Comando de quem não é admin recebe uma resposta gentil com a lista de admins; outros
   comentários são ignorados.
4. **Criação.** O `/aprovar` põe `aprovado` e `criando`, e o job seguinte roda
   `hermes novo --apply --issue N` no environment `hermes-governanca`, onde fica a chave da App.
   O pedido usado é o do evento do `/aprovar` (o mesmo corpo que o admin viu). Deu certo:
   `pronto` e a issue fecha, com o link do repositório e o do PR de governança. Deu errado: o
   erro vai para a issue e `criando` sai; um novo `/aprovar` continua de onde parou. Pedido com
   `criando`, `pronto` ou `recusado` não é validado nem decidido de novo.
5. **Governança.** O PR que acrescenta o repositório a `governanca.repositorios` é revisado e
   mergeado como qualquer mudança no `hermes-org.yml` (com a simulação da org, ADR 0036). O merge
   liga o ruleset `hermes-main` com o check Hermes CI, a fila de merge e os environments. A
   partir daí, o portal mostra o repositório.

Os jobs de plano e de decisão têm só `contents: read` e `issues: write` com o `GITHUB_TOKEN`;
só o job de criação alcança o environment e a chave da App. Um pedido por issue roda por vez
(`concurrency`), para que uma edição e o `/aprovar` não corram juntos.

## 4. Templates versionados com o engine

Os templates (`templates/stacks/`, `templates/ai/`, `templates/novo/`) andam com a versão do
engine. O repositório novo fixa a mesma versão no `engine.ref`, nos callers e na
`banco.imagem_base`. Imagens base dos `Dockerfile`s têm tag fixa e o Dependabot as atualiza no
repositório gerado. Levar uma mudança de template (por exemplo, uma regra nova no `AGENTS.md`)
para repositórios que já existem é uma decisão à parte: o `hermes bump` pode passar a fazer isso.

**Consequências.**

- Repositório novo entra no padrão no primeiro commit, com CODEOWNERS, push protection e um
  `AGENTS.md` que ensina o padrão aos assistentes de IA.
- O portal continua sem escrever no GitHub, salvo disparar a promoção e abrir a issue de pedido
  de repositório; quem cria é o engine, com a App Governança, depois do aceite de um admin.
- A App Hermes Governança passa a criar repositórios na org (ela já tem `administration: write`).
- Os templates viram código do engine: mudam por PR, com testes que geram cada combinação de
  stack, tipo e banco e conferem o `hermes.yml`, os targets e o CODEOWNERS.
- Até o merge do PR de governança, o repositório não tem ruleset: no intervalo valem o push
  protection, o squash-only e a permissão-base da org. Por isso o PR de governança é o passo
  seguinte do mesmo aceite, não uma tarefa para depois.

## Adendo (09/12/2026): auto-init e primeiro commit normal

**Contexto.** O `--apply` criava o repositório sem auto-init. Como a Git Data API não escreve em
repositório vazio, o Hermes gravava um arquivo provisório e trocava a `main` pelo commit
definitivo, sem pai, com `force`. Era a única troca não fast-forward do Hermes: contrariava a
regra "nunca force-push", abria uma janela em que a `main` apontava para um commit provisório e
falhava onde uma regra da org proíbe `force` (aí ficavam dois commits e um aviso).

**Decisão.**

- O repositório é criado com `auto_init: true`: o GitHub grava o commit inicial (`Initial
  commit`, só com um `README.md`) e a `main` existe desde a criação.
- A árvore gerada entra num **commit normal**, filho do commit inicial: árvore completa (sem
  `base_tree`), então o `README.md` do auto-init dá lugar ao do Hermes no mesmo commit. A `main`
  anda com `force: false` (fast-forward).
- Logo depois da criação, a `main` do auto-init pode levar um instante para aparecer: o Hermes
  espera um pouco (1 s, 2 s e 4 s) antes de concluir que o repositório está vazio.
- **Idempotente como antes.** `main` com o commit do Hermes: nada a gravar (não duplica).
  `main` só com o commit inicial: recebe o commit. Repositório vazio (criado por uma versão
  anterior): o Hermes grava um commit inicial pela API de conteúdo e segue igual. Qualquer outro
  conteúdo, inclusive commits por cima do inicial: erro, nada é sobrescrito.

**Consequências.** O histórico do repositório novo tem dois commits (`Initial commit` e
`chore: repositório criado pelo Hermes`). O Hermes não move mais nenhuma branch com `force`, e o
`--apply` funciona igual numa org que proíbe force push.
