# Repositório novo: `hermes novo`

O `hermes novo` cria um repositório **pronto para o Hermes e seguro desde o primeiro commit**,
no padrão de monorepo (ou como single repo, com um target na raiz). É o motor dos botões
"Criar monorepo" e "Criar single repo" do portal ([ADR 0038](../adr/0038-criacao-de-repositorios.md)).

```text
hermes novo --spec novo.json --org ORG [--config hermes-org.yml] [--apply]
            [--issue N --issue-repo OWNER/REPO] [--saida-md ARQ] [--materializar DIR]
            [--versao-engine X.Y.Z]
```

| Opção | O quê |
|---|---|
| `--spec` | o pedido (JSON ou YAML), no contrato `schemas/hermes-novo.schema.json` |
| `--org` | org do GitHub onde o repositório nasce (e dona do `.github`) |
| `--config` | `hermes-org.yml` da org: engine, registry e link da documentação (padrão: `./hermes-org.yml`) |
| `--apply` | cria de verdade; sem ele, só mostra o plano. Requer `GH_TOKEN` |
| `--issue`, `--issue-repo` | issue do pedido: o plano (sem `--apply`) ou o resultado (com `--apply`) vira um comentário nela. `--issue-repo` padrão: `<org>/.github` |
| `--saida-md` | grava o mesmo resumo em Markdown num arquivo |
| `--materializar` | grava a árvore gerada numa pasta local (para olhar, buildar ou testar) |
| `--versao-engine` | versão do engine fixada no repositório (padrão: a do engine que roda) |

## O pedido

```json
{
  "version": 1,
  "tipo": "monorepo",
  "nome": "varejo-lojas-loja",
  "produto": "loja",
  "descricao": "Loja de exemplo.",
  "visibilidade": "private",
  "times": {"squad": "squad-loja", "lead": "squad-loja-lead", "release_manager": "squad-loja-release-manager"},
  "alvos": [
    {"categoria": "backend", "nome": "loja-api", "bc": null, "stack": "dotnet", "banco": true, "porta": 8080},
    {"categoria": "backend", "nome": "api", "bc": "catalogo", "stack": "java", "banco": true, "porta": 8081},
    {"categoria": "frontend", "nome": "web-portal", "bc": null, "stack": "angular", "banco": false, "porta": 8080}
  ],
  "seguranca": {"nivel": "bronze", "modo": "warn"},
  "pedido_por": "login-de-quem-pediu"
}
```

| Campo | Regra |
|---|---|
| `tipo` | `monorepo` ou `single` |
| `nome` | kebab-case, 3 a 63 caracteres (`^[a-z][a-z0-9-]*[a-z0-9]$`). No monorepo, o recomendado é `<bu>-<vertical>-<produto>` |
| `produto` | kebab-case, 2 a 40 caracteres; vira o `produto` do `hermes.yml` |
| `descricao` | até 200 caracteres |
| `visibilidade` | `private` (padrão) ou `internal`. Público não é oferecido |
| `times` | slugs de times do GitHub (sem a org). Vazio: `squad-<produto>`, `squad-<produto>-lead` e `squad-<produto>-release-manager` |
| `alvos` | single: exatamente 1 (`categoria`, `nome` e `bc` são ignorados; o target fica na raiz, ID `root`). Monorepo: 1 a 20 |
| `alvos[].categoria` | `backend`, `frontend` ou `services` (pasta em `apps/`) |
| `alvos[].nome`, `alvos[].bc` | kebab-case. Sem `bc`: `apps/<categoria>/<nome>/`, ID `<nome>`. Com `bc`: `apps/<categoria>/<bc>/<nome>/`, ID `<bc>-<nome>` |
| `alvos[].stack` | `dotnet`, `java` ou `angular` |
| `alvos[].banco` | migrações Liquibase ([banco](banco.md)). `angular` não tem banco |
| `alvos[].porta` | porta HTTP do contêiner, 1024 a 65535 (padrão 8080) |
| `seguranca.nivel` | nomes do engine: `bronze` (padrão), `silver` ou `gold`. `wood` não é oferecido para repositório novo |
| `seguranca.modo` | `warn` (padrão) ou `block` |
| `fila_de_merge` | `true` ou `false` (opcional): vai para o `hermes.yml` do repositório. Ausente: a fila da org (`governanca.fila_de_merge`). Dá para começar sem e ligar depois, no `hermes.yml` ([ADR 0040](../adr/0040-fila-de-merge-por-repositorio.md)) |
| `pedido_por` | login do GitHub de quem pediu |

IDs repetidos (inclusive entre um target direto `loja-api` e o subtarget `api` do contexto
`loja`) e um target com o mesmo nome de um bounded context da mesma categoria são recusados.
O ID só precisa ser único no repositório: a imagem é `<registry>/<repositório>/<ID>` (ADR 0039),
então outro repositório da org pode ter um target com o mesmo ID.
Validar só o pedido: `hermes-schemas validate novo.json novo`.

## O que é gerado

| Arquivo | O quê |
|---|---|
| `hermes.yml` | o mesmo do `hermes init`, com `alvos.smoke` de cada target (`/health`, `contem: ok`) e, se algum target tem banco, `banco.modo: aplicar` e `banco.imagem_base`: a do `hermes-org.yml` (`banco.imagem_base`, um espelho da org), se houver; senão `ghcr.io/<dono do engine>/hermes-liquibase:<versão>` |
| `.github/workflows/hermes*.yml`, `.hermes/waivers.yml` | os callers e os waivers do `hermes init` |
| `.github/CODEOWNERS` | padrão de monorepo: `devops` por padrão, a squad em `/apps/`, `banco-de-dados` em `/infra/database/`, `sre` em `/infra/kubernetes/`, o release manager em `/infra/releases/`, o lead em `/hermes.yml`, `/.github/` e `/docs/adr/`. No single repo, a squad é dona de `*` |
| app de cada target | .NET 8 (`<ID>.sln`, `src/<Produto>.<Target>.Api/`, teste xUnit), Java 21 (`pom.xml`, `App.java`, teste JUnit) ou Angular (`package.json` com `package-lock.json`, `angular.json`, teste com `node --test`). Todos respondem `GET /health` com `{"status":"ok"}` |
| `Dockerfile` de cada target | multi-stage, contexto = raiz do repositório, imagens base com tag fixa, usuário não root, `HEALTHCHECK` (o próprio app consulta `/health`; no nginx, `wget`) |
| `infra/kubernetes/kustomize/<ID>/` | `base/` (Deployment com a imagem `<registry>/<repositório>/<ID>`, probes e `readOnlyRootFilesystem`, Service) e `overlays/{dev,homolog}/` sem `images:` (o digest vem da promoção); o overlay de `prod` nasce na primeira promoção para produção, já com o digest (um overlay novo sem digest reprova com CFG011) |
| banco | `infra/database/liquibase/<ID>/changelog-master.xml` vazio (o cabeçalho explica expandir e contrair e DB001 a DB005), `infra/kubernetes/components/liquibase/` e, em dev e homolog, o `banco.yaml` e o componente. Em prod, o componente entra depois que a primeira promoção trouxer o digest da imagem de migração (CFG011) |
| `Makefile`, `compose.yaml`, `.env.example` | `make local-up`, `db-migrate`, `test` (`hermes ci --execute`), `plan`, `doctor`, `validate` |
| `.devcontainer/devcontainer.json` | as stacks do repositório, Docker e uv |
| `.github/dependabot.yml` | o ecossistema de cada stack, `docker` e `github-actions`, semanal e com espera de 7 dias |
| `README.md`, `catalog-info.yaml`, `docs/adr/0001-registro-de-decisoes.md`, `.gitignore`, `.editorconfig`, `.dockerignore` | o básico do repositório |

### Skills de IA

Os textos moram em `src/hermes/templates/ai/` e são versionados com o engine. Cada regra é
escrita uma vez e entra em todos os arquivos que precisam dela:

| Arquivo | O quê |
|---|---|
| `AGENTS.md` | fonte única: targets, padrão de monorepo (ou de single repo), comandos, regras (CMT001, TBD001 a TBD003, segredos, arquivos do Hermes), por stack, banco (expandir e contrair, DB001 a DB005) e ownership |
| `CLAUDE.md` | `@AGENTS.md` e o que é só do Claude Code |
| `.claude/skills/novo-target/SKILL.md` | criar um target completo (só no monorepo) |
| `.claude/skills/novo-bounded-context/SKILL.md` | criar um bounded context (só no monorepo) |
| `.claude/skills/nova-migracao/SKILL.md` | changeSet com rollback, expandir e contrair |
| `.claude/skills/revisar-antes-do-pr/SKILL.md` | os checks do Hermes CI antes do PR |
| `.github/copilot-instructions.md` | as mesmas regras do `AGENTS.md` |
| `.github/instructions/*.instructions.md` | por stack (com `applyTo` nas pastas dos targets), Kubernetes e banco |

Antes de devolver a árvore, o comando confere o que o CI do repositório novo vai conferir:
`hermes.yml` contra o contrato, os targets descobertos iguais aos pedidos (IDs, stacks e
pastas), base do Kustomize de todo target com `Dockerfile` e todo YAML e JSON legível.

## `--apply`

Usa o `GH_TOKEN` com as mesmas regras do `hermes setup org`: token da App Hermes Governança; o
PAT só vale se a org permitir (`governanca.permitir_pat`, ADR 0027).

1. **Cria o repositório** (`POST /orgs/<org>/repos`), privado ou interno, com auto-init (o
   GitHub grava o `Initial commit` com um `README.md`), já com merge só por squash (título e
   corpo do PR), auto-merge e apagar a branch no merge.
2. **Primeiro commit do Hermes** na branch padrão: `chore: repositório criado pelo Hermes`, um
   commit normal por cima do `Initial commit`, com a árvore gerada inteira (o `README.md` do
   auto-init dá lugar ao do Hermes). A branch anda sem `force` (fast-forward), então funciona
   também numa org que proíbe force push ([ADR 0038, adendo de
   09/12/2026](../adr/0038-criacao-de-repositorios.md)).
3. **Segurança já ligada**: secret scanning com push protection, alertas do Dependabot e
   correções automáticas. O que o plano da org não permitir vira aviso; a governança tenta de
   novo.
4. **PR de governança** no `<org>/.github` (branch `hermes/novo-<nome>`): acrescenta o
   repositório a `governanca.repositorios` do `hermes-org.yml`, sem mexer no resto do arquivo
   (lista em linha ou em bloco). O merge desse PR é o aceite: a governança diária aplica o ruleset
   `hermes-main` com o check **Hermes CI**, a fila de merge e os environments.
5. **Times**: os do `CODEOWNERS` que ainda não existem na org aparecem como aviso e no corpo do
   PR de governança.
6. **Issue do pedido** (`--issue`): comentário com o link do repositório, o do PR de governança e
   os próximos passos.

**Rodar de novo** depois de uma falha continua de onde parou: repositório que já existe não é
criado de novo; só com o `Initial commit` (ou vazio, se criado por uma versão anterior) recebe
o commit; com o commit do Hermes fica como está, sem duplicar; PR de governança aberto é reaproveitado. Repositório com conteúdo que o Hermes
não criou é erro (código 3), e nada é sobrescrito.

## Pedido por issue (`hermes novo-pedido`)

O fluxo do portal ([ADR 0038, §3](../adr/0038-criacao-de-repositorios.md)) roda no `.github`, no
workflow `hermes-novo-repo.yml` que o `hermes setup org` instala (caller do `novo-repo.yml`
reutilizável do engine), junto com as etiquetas `hermes-novo-repo`, `aprovado`, `criando`,
`pronto`, `recusado` e `invalido`.

| Quando | O que acontece |
|---|---|
| issue `hermes: criar <nome>` aberta ou editada (ou com a etiqueta `hermes-novo-repo`) | `hermes novo-pedido validar`: põe a etiqueta, lê o primeiro bloco ```json do corpo, troca `pedido_por` pelo autor da issue e publica o plano. Inválido: o erro no mesmo comentário e a etiqueta `invalido` |
| admin comenta `/aprovar` | `hermes novo-pedido decidir`: confere o admin (`administradores`, login ou `<org>*<time>`), os quatro olhos (não o autor) e o pedido; põe `aprovado` e `criando`. O job `criar`, no environment `hermes-governanca`, roda `hermes novo-pedido extrair` e `hermes novo --apply --issue N`; no fim, `hermes novo-pedido concluir` põe `pronto` e fecha a issue, ou comenta a falha e tira `criando` |
| admin comenta `/recusar <motivo>` | etiqueta `recusado`, o motivo num comentário e a issue fechada |
| quem não é admin comenta `/aprovar` ou `/recusar` | resposta gentil com a lista de admins; nada muda |

Times em `administradores` só valem com a App Hermes Leitura configurada (o `GITHUB_TOKEN` não lê
membros de time); sem ela, valem os logins da lista. Para pedir sem o portal, abra a issue à mão
no `.github` com o título `hermes: criar <nome>` e o pedido num bloco ```json.

## Testar localmente

```bash
hermes novo --spec examples/novo/monorepo.json --org acme --config examples/hermes-org.yml \
  --materializar /tmp/loja
cd /tmp/loja && git init -q && git add . && git commit -qm "chore: repositório criado pelo Hermes"
hermes doctor --org ../hermes-org.yml
docker build -f apps/backend/loja-api/Dockerfile .
```
