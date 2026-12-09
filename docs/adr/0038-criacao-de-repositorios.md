# 0038 — Criação de repositórios pelo Hermes

**Status.** Proposto (09/12). O comando `hermes novo` está em vigor desde a v0.43.0; o fluxo de
pedido e aceite por issue no `.github` (§3) é o próximo passo.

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
repositório é privado ou interno (público não é oferecido) e nasce com um commit só, feito pela
App Hermes Governança. Como a Git Data API não escreve em repositório vazio, o Hermes grava um
arquivo provisório e troca a branch pelo commit definitivo, sem pai; é a única troca não
fast-forward que o Hermes faz, num repositório que ele acabou de criar e que ninguém mais usou.
Se uma regra da org a proibir, o commit definitivo entra por cima do provisório.

**Idempotente.** Rodar de novo continua de onde parou e nunca sobrescreve o que o Hermes não
criou.

## 3. Pedido e aceite por issue (próximo passo)

1. **Pedido.** O portal envia o pedido por `workflow_dispatch` de `hermes-criar-repo.yml` no
   `.github`, com o token de quem pediu (as proteções da promoção: CSRF, limite de taxa e
   auditoria). O workflow roda `hermes novo` sem `--apply` e abre uma issue
   `hermes: criar <nome>`, com a etiqueta `hermes-novo-repo`, o pedido e o plano
   (`--saida-md`, `--issue`).
2. **Aceite.** Um admin da plataforma (lista `administradores` do `hermes-org.yml`) comenta
   `/aprovar`. Quatro olhos: quem aprova não pode ser quem pediu. `/recusar <motivo>` fecha a
   issue.
3. **Criação.** O workflow do aceite roda `hermes novo --apply --issue N` no environment
   `hermes-governanca`, onde fica a chave da App, e comenta na issue o link do repositório e o do
   PR de governança.
4. **Governança.** O PR que acrescenta o repositório a `governanca.repositorios` é revisado e
   mergeado como qualquer mudança no `hermes-org.yml` (com a simulação da org, ADR 0036). O merge
   liga o ruleset `hermes-main` com o check Hermes CI, a fila de merge e os environments. A
   partir daí, o portal mostra o repositório.

## 4. Templates versionados com o engine

Os templates (`templates/stacks/`, `templates/ai/`, `templates/novo/`) andam com a versão do
engine. O repositório novo fixa a mesma versão no `engine.ref`, nos callers e na
`banco.imagem_base`. Imagens base dos `Dockerfile`s têm tag fixa e o Dependabot as atualiza no
repositório gerado. Levar uma mudança de template (por exemplo, uma regra nova no `AGENTS.md`)
para repositórios que já existem é uma decisão à parte: o `hermes bump` pode passar a fazer isso.

**Consequências.**

- Repositório novo entra no padrão no primeiro commit, com CODEOWNERS, push protection e um
  `AGENTS.md` que ensina o padrão aos assistentes de IA.
- O portal continua sem escrever no GitHub, salvo os dois dispatches (promover e pedir
  repositório); quem cria é o engine, com a App Governança, depois do aceite de um admin.
- A App Hermes Governança passa a criar repositórios na org (ela já tem `administration: write`).
- Os templates viram código do engine: mudam por PR, com testes que geram cada combinação de
  stack, tipo e banco e conferem o `hermes.yml`, os targets e o CODEOWNERS.
- Até o merge do PR de governança, o repositório não tem ruleset: no intervalo valem o push
  protection, o squash-only e a permissão-base da org. Por isso o PR de governança é o passo
  seguinte do mesmo aceite, não uma tarefa para depois.
