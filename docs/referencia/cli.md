# Referência do CLI `hermes`

Todos os comandos aceitam `--repo DIR` (padrão: diretório atual) e `--org hermes-org.yml`, que
define os pisos de segurança, os limites de waiver e o engine da org.

| Comando | O que faz | Precisa de Docker? |
|---|---|---|
| `hermes validate` | Valida `hermes.yml`, `.hermes/waivers.yml` e o piso da org | não |
| `hermes plan --base REV [--head REV] [--why] [--json]` | Diz quais targets rodam, em que ordem e por quê | não |
| `hermes init [--produto X] [--engine-repo O/R] [--engine-ref hermes/vX.Y.Z] [--registry R] [--repositorio NOME] [--nivel N] [--modo M] [--dry-run]` | Cria `hermes.yml`, `waivers.yml`, os callers (inclusive o do [quebra-vidro](quebra-vidro.md)) e, com registry (flag ou `--org`), a base do Kustomize (Deployment) de cada target com Dockerfile, com a imagem `<registry>/<repositório>/<target>` (`--repositorio`: o nome no GitHub; padrão: o nome da pasta). O produto vem do `hermes.yml` existente. Nunca sobrescreve | não |
| `hermes doctor` | Checklist: git, contratos, caller alinhado ao engine, caller da promoção sob demanda (aviso), secrets do Teams nos callers (aviso), targets | não |
| `hermes novo --spec F --org ORG [--config hermes-org.yml] [--apply] [--issue N --issue-repo O/R] [--saida-md F] [--materializar DIR]` | Cria um repositório (monorepo ou single) pronto para o Hermes e seguro desde o primeiro commit: `hermes.yml`, callers, CODEOWNERS, app mínimo e `Dockerfile` por stack, Kustomize, banco, `Makefile`, Dev Container e skills de IA. Sem `--apply`, só mostra o plano; com ele, cria o repositório, liga push protection e Dependabot e abre o PR de governança no `.github` (ADR 0038). Veja [novo](novo.md). `--apply` requer `GH_TOKEN` | não |
| `hermes novo-pedido validar\|decidir\|extrair\|concluir` | Pedido de repositório por issue no `.github`, a partir do evento do Actions (workflow `novo-repo.yml`): plano ou erro na issue, `/aprovar` e `/recusar <motivo>` de um admin (quatro olhos), o pedido para o `--apply` e as etiquetas do resultado (ADR 0038, §3). Veja [novo](novo.md#pedido-por-issue-hermes-novo-pedido) | não |
| `hermes ci [--report F] [--engine-ref R] [--execute] [--registry R] [--gate G]` | No CI: lê o evento (`GITHUB_*`), valida, planeja, grava `hermes-report.json` e o resumo do job. A raiz das imagens é o `--registry` (no workflow, a variable `HERMES_REGISTRY`), senão o `registry` do `hermes-org.yml`, senão `ghcr.io/<dono do repositório>`; a imagem de cada target é `<raiz>/<repositório>/<target>` (repositório em minúsculas, ADR 0039). Local: `--base/--head`. Com `--gate politica`, avalia só as regras e grava a saída `gates` (os jobs de gate que rodam). Com `--gate secrets\|sast\|vulnerability\|sca\|sbom\|test\|signature\|build`, roda só esse gate, com o log inteiro em grupos e anotações na linha (ADR 0032) | com `--execute` |
| `hermes relatorio juntar [--partes DIR] [--report F]` | No job Relatório: junta os `hermes-report-<job>.json` da pasta num `hermes-report.json`. `HERMES_GATES` diz quais gates eram esperados; o que faltar vira INF001. Sai com o código do relatório juntado | não |
| `hermes leitura` | No CI: lê o `hermes-org.yml` e os membros dos times com a App Hermes Leitura, antes do passo que roda o código do PR, e revoga o token ([apps](apps.md)) | não |
| `hermes assinar [--report F]` | Em push que entrega: assina as imagens do relatório (job próprio, o único com `id-token: write`). Exige `HERMES_RELATORIO_SHA256` | sim |
| `hermes promote [--report F]` | Em push confiável: abre o PR de promoção (título com a etapa e as versões, `hermes: promover homolog (abc1234) · etapa 3/5 · loja-api 1.3.2 → 1.4.0`) e atualiza o comentário **Caminho até produção** dos PRs de código que mudaram de etapa (ADR 0034) (primeiro ambiente com digests novos, o seguinte após merge de uma promoção, ou a candidata antes da produção). Roda o smoke; com `implantacao.confirmar`, antes espera o GitHub Deployment do CD (sem ele: DPL001, código 1, nada segue; ADR 0031). Grava `smoke` e `delivery` no relatório. No Actions, confere o relatório (`HERMES_RELATORIO_SHA256`). Requer `HERMES_TOKEN` | não |
| `hermes promote --ambiente X [--target T] [--motivo M]` | Promoção sob demanda (workflow `hermes-promover`): abre para o ambiente X o mesmo PR da cadeia automática, com os digests do ambiente anterior (`promove_de`). Veja abaixo. Requer `HERMES_TOKEN` | não |
| `hermes rollback --ambiente X [--target T] [--digest D] [--motivo M]` | Abre o PR que devolve o ambiente ao último digest não rejeitado (histórico do overlay) ou ao digest pedido. Veja abaixo. Requer `HERMES_TOKEN` | não |
| `hermes ambientes [--repo DIR] [--json]` | Matriz de targets por ambiente (versão e digest da imagem da aplicação de cada um, lidos dos overlays e do `hermes-origem.yaml` da branch padrão) e, com token, o que espera alguém: PR aberto de cada etapa, quem aprova ou faz o merge (ADR 0034) | não |
| `hermes metricas [--repo DIR] [--dias N] [--json] [--saida ARQ] [--sem-github]` | DORA (lead time do merge até produção, entregas, taxa de falha, MTTR) e indicadores trunk-based (tamanho do PR, idade da branch, % do tempo com a main verde, o que TBD001–TBD003 teriam bloqueado), do git e, com token, do GitHub. `--saida` grava o JSON que o portal lê (artefato `hermes-metricas`, ADR 0035) | não |
| `hermes quarentena [--rev R]` | Lista os digests rejeitados por rollback e o arquivo que libera cada um (ADR 0028) | não |
| `hermes status [--report F]` | Publica o commit status `Hermes CI` a partir de `NEEDS_JSON` (job pulado = falha; `assinar` e `entrega` só podem estar pulados em evento que não entrega). Com o relatório, a descrição diz o gate e a regra (`1 gate falhou: Segredos (SEC001)`), e o estado fica `pending` quando só falta aprovação (ADR 0032). Em push na main vermelha, o relatório diz quais targets avisar; em PR ou push de linha de manutenção ligada, publica também `Hermes Linha` (ADR 0026) | não |
| `hermes comment [--report hermes-report.json]` | Cria ou atualiza o comentário do Hermes no PR com o relatório (em `pull_request` e `pull_request_review`, para refletir aprovações; usa o `GITHUB_TOKEN`; nunca reprova) | não |
| `hermes apps criar ORG --config hermes-org.yml [--prefixo P] [--nome APP=NOME] [--app APP] [--repos-entrega A,B] [--chaves DIR]` | Cria os GitHub Apps do Hermes pelo navegador. Veja abaixo | não |
| `hermes apps conferir ORG --config hermes-org.yml [--app APP] [--repos-entrega A,B] [--chaves DIR]` | Compara permissões e repositórios dos Apps com o esperado (1 = difere) | não |
| `hermes apps registrar ORG --config hermes-org.yml --app APP [--id N --pem F] [--chaves DIR]` | Registra um App que já existe, ou o nome novo de um já registrado | não |
| `hermes bump [--org ORG] [--config hermes-org.yml] [--versao hermes/vX.Y.Z] [--dry-run] [--reverter hermes/vX.Y.Z]` | Saída em anéis do engine (ADR 0036): abre o PR `hermes/bump-X.Y.Z` nos repositórios da org cujo anel chegou e que ainda usam versão anterior. `--dry-run` só mostra o plano; `--reverter` volta, em lote, quem mergeou aquele bump. Veja abaixo. Requer `GH_TOKEN` | não |
| `hermes org simular --antes F\|REV:F --depois F [--org ORG] [--json] [--saida F] [--comentar]` | Simula um `hermes-org.yml` novo sobre cada repositório da org que usa o Hermes (ADR 0036, §5): quem ficaria vermelho, quem muda de comportamento e o que afrouxa (GOV010) ou aperta. Só lê. `--comentar` publica no PR do `.github`. Sai com 2 se o arquivo novo for inválido. Veja abaixo. Requer `GH_TOKEN` | não |
| `hermes setup org ORG --config hermes-org.yml [--apply] [--sem-pat-mesmo-assim]` | Aplica arquivo da org, variables, rulesets e Environments (inclui os das Apps). Sem `--apply`, só mostra o plano. Requer `GH_TOKEN` | não |
| `hermes politicas auditar --org ORG --catalogo catalogo.yml --regras policy/ --saida DIR [--historico DIR] [--apenas-coletar] [--opa container\|local]` | Coleta o estado da org (só leitura) e avalia as políticas no OPA (ADR 0023). Sai com 0 mesmo com regras não conformes. Requer `GH_TOKEN` | não |
| `hermes notificar teste [--org F] [--repositorio O/R] [--canal C \| --target ID [--hermes-yml F]]` | Manda um card de exemplo a um canal do Teams para validar a configuração (ADR 0024/0025): `padrao` (`HERMES_TEAMS_WEBHOOK`), o canal `--canal` (`HERMES_TEAMS_CANAIS`) ou o canal que o target `--target` usa pelo `hermes.yml`. Canal sem webhook sai com 2; falha no envio sai com 4 | não |
| `hermes quebra-vidro [--repo DIR]` | No push da branch padrão (workflow `hermes-quebra-vidro`): abre a issue de pós-mortem `quebra-vidro: <sha7> <título>` de cada commit que entrou sem PR ou sem o `Hermes CI` verde no PR, e avisa no Teams. Só age com `governanca.quebra_vidro` no repositório governado; nunca reprova a entrega. Veja [quebra-vidro](quebra-vidro.md) | não |
| `hermes-schemas export\|check\|validate` | Gera, confere e valida os contratos | não |

## `hermes plan`

- A config, os waivers e a política vêm de `--base` (ADR 0003). O head só fornece o diff.
- Um clone raso (`fetch-depth: 1`) **falha** com código 4. Use `fetch-depth: 0`.
- `--json` produz a seção `plan` do `hermes-report.json`.

Como cada arquivo alterado é classificado:

| Arquivo alterado | Efeito |
|---|---|
| `hermes.yml`, `.hermes/*`, `.github/*`, `global.json`, `Directory.*.props`, `nuget.config` | todos os targets |
| dentro de um target | esse target (o mais profundo) e todos os seus dependentes |
| raiz de bounded context (`apps/<categoria>/<bc>/`, fora dos subtargets) | todos os subtargets do contexto |
| `docs/*`, `*.md`, `LICENSE`, `infra/*`, `observability/*` | nenhum target |
| qualquer outro (não mapeado) | todos os targets (conservador) |

Os targets são descobertos pelos marcadores de cada stack:

IDs seguem o padrão de monorepo:

| Onde | ID |
|---|---|
| `apps/<categoria>/<target>/` | `<target>` |
| `apps/<categoria>/<bc>/<sub>/` | `<bc>-<sub>` |
| `shared/libraries/<lib>/` | `<lib>` |
| outro caminho | caminho com `-` (compatibilidade) |

IDs repetidos são erro. O mesmo ID é usado em imagens (`<registry>/<repositório>/<id>`, ADR 0039), overlays (`infra/kubernetes/kustomize/<id>/`) e checks. O ID só precisa ser único no repositório: a imagem leva o nome do repositório.

| Stack | Marcadores |
|---|---|
| dotnet | `*.sln` na raiz do target (os `.csproj` de `src/` e `tests/` pertencem a ele); sem `.sln`, cada `*.csproj` |
| java | `pom.xml`, `build.gradle(.kts)` |
| angular | `angular.json` |

As dependências .NET vêm de `<ProjectReference>`.

## `hermes promote --ambiente` (promoção sob demanda)

Abre o PR de promoção sem esperar a cadeia automática. Quem usa: o workflow
`hermes-promover` (Actions → hermes-promover → Run workflow) e o portal, que dispara o mesmo
workflow pela API. O dispatch **só abre o PR**: `Hermes CI`, aprovações e congelamento
continuam valendo nele (ADR 0019).

| Flag | O que é |
|---|---|
| `--ambiente X` | Ambiente de **destino**. Precisa ter `promove_de` no `hermes.yml` |
| `--target T` | Só este target. Repita a flag ou separe por vírgula. Vazio = todos os que diferem |
| `--motivo M` | Vai para o PR, junto com quem pediu (`GITHUB_ACTOR`) |

Fora do Actions, este comando e o `hermes rollback` agem no repositório do remote `origin` do clone
(github.com) e na branch padrão dele, ou em `GITHUB_REPOSITORY=owner/nome`. Sem nenhum dos dois, saem
com 2 e a explicação.

O que acontece:

- O Hermes lê os digests que estão hoje no overlay do ambiente de origem (`promove_de`) e
  compara com os do destino.
- Destino comum: abre `hermes: promover <X> (<sha7>)`, com auto-merge se o destino for
  `automatico`.
- Destino com `producao: true`: abre `hermes: candidata <N> para <X>` e grava a etiqueta
  `vX.Y.Z-rc.<N>`, igual à cadeia.
- Já existe um PR aberto para o mesmo destino? Se for do mesmo commit, ele é atualizado no
  lugar. Se for de outro commit, o novo PR o substitui (o antigo é fechado com
  `hermes:substituido`) **e leva os targets dele**, mesmo com `--target`. O que não é mais válido
  sai com o motivo no PR e no log.

| Saída | Quando |
|---|---|
| 0 | PR aberto ou atualizado; ou "nada a promover" (destino já tem os mesmos digests), com aviso |
| 2 | Ambiente não existe, não tem `promove_de` ou o target não tem imagem na origem |
| 3 | Ambiente em `ciclo.entrega.pausar`, target em quarentena, token recusado pela org (`permitir_pat: false`) ou disparo fora da branch padrão |
| 4 | Sem `HERMES_TOKEN`, `hermes-org.yml` ilegível ou falha na API do GitHub |

Caller gerado pelo `hermes init` (`.github/workflows/hermes-promover.yml`):

| Input | Obrigatório | O que é |
|---|---|---|
| `ambiente` | sim | Ambiente de destino |
| `target` | não | Target (vazio = todos) |
| `motivo` | não | Motivo, vai para o PR |

Ele chama o workflow reutilizável `<engine>/.github/workflows/promote.yml@hermes/vX.Y.Z`. Os
inputs chegam ao comando por variável de ambiente, nunca colados no shell.

## `hermes rollback`

| Flag (input do `hermes-rollback`) | O que é |
|---|---|
| `--ambiente X` | Ambiente a voltar |
| `--target T` | Só este target (repita ou separe por vírgula). Vazio = os que a última promoção ainda em vigor pôs no ambiente. `*` = todos |
| `--digest D` | Digest completo que o target **já usou** nesse ambiente. Exige um target. Vazio = o último não rejeitado |
| `--motivo M` | Vai para o PR |

Recusas (código 3): target sem overlay, digest inválido, nunca usado, em quarentena ou já em uso, e
reexecução de um pedido antigo depois que o ambiente mudou.

O digest que sai fica em **quarentena** nesse ambiente: rollback, promoção, candidata e PR manual não
o trazem de volta. Depois do merge do rollback, o smoke roda nos targets que voltaram.

### Liberar um digest

1. `hermes quarentena` mostra o que está rejeitado e o arquivo pronto.
2. Abra um PR **só** com esse arquivo, com o motivo:

   ```yaml
   # .hermes/quarentena/dev-loja-api-1a2b3c4.yml
   ambiente: dev
   alvo: loja-api
   digest: sha256:...              # completo
   rollback: 1a2b3c4...            # commit do rollback na main, completo
   motivo: "a falha era do banco, não da imagem"
   ```

3. Um aprovador de produção (exceto quem abriu o PR) aprova (QUA003).
4. Depois do merge, o próprio push retoma o target no ambiente liberado: pelo build no primeiro
   ambiente; nos demais, pela promoção (ou candidata) do digest que está no ambiente anterior. Uma nova rejeição pede outra liberação.

Callers antigos do `hermes-rollback` continuam funcionando, sem os inputs novos. Para tê-los, copie o
caller do `hermes init` (`target` e `digest`).

## Códigos de saída

0 passou · 1 check falhou · 2 config inválida · 3 bloqueado por política · 4 infraestrutura.

## `hermes politicas auditar`

```bash
export GH_TOKEN=$(gh auth token)
hermes politicas auditar --org acme --catalogo catalogo.yml \
  --regras ../hermes-politicas/policy --saida auditoria/
```

Só faz chamadas GET. Grava `auditoria/estado.json` (o estado da org, contrato v2) e
`auditoria/conformidade.json` (o relatório do OPA, mais a proveniência: versão do engine, commit e
hash das regras (commit `null` se elas foram editadas), hash do catálogo e do estado) e mostra um resumo: quantas regras em cada status,
por domínio as não conformes, se a coleta ficou incompleta e até quando o relatório vale. Nenhuma regra mora no Hermes: o
catálogo e as checagens Rego vêm do repositório de políticas (ADR 0023).

- `--historico DIR`: guarda também uma cópia datada em `DIR/<org>/` (ex.:
  `20261203T103000Z-conformidade.json`). Tem dados da org: use uma pasta privada.
- `--apenas-coletar`: só grava o `estado.json`.
- `--opa container` (padrão): OPA 1.x numa imagem fixada por digest, via Dagger.
  `--opa local`: usa o `opa` do PATH (offline).
- O que o token não consegue ler vira `null` no estado, e a regra fica `a_verificar`. Se o token não
  vê todos os repositórios da org, as regras de repositório também ficam.
- Sai com 0 mesmo com regras não conformes; falha do GitHub ou do OPA sai com 4.

## Notificações no Teams

O Hermes avisa no Teams o que acontece na entrega (ADR 0024). Eventos:
`aprovacao_pendente`, `promovido`, `falha`, `hotfix`, `rollback`, `release` e `quebra_vidro`. Cada squad pode
receber no próprio canal os avisos dos seus targets (ADR 0025).

### Canais (secrets)

| Secret | Conteúdo | Canal |
|---|---|---|
| `HERMES_TEAMS_WEBHOOK` | URL do webhook | `padrao` |
| `HERMES_TEAMS_CANAIS` (opcional) | JSON `{"<canal>": "https://...", ...}` | um por chave (minúsculas e hífens) |

1. Em cada canal, crie um webhook (Workflows → "Post to a channel when a webhook request is
   received") e copie a URL.
2. Guarde as URLs como secrets **da org** (um secret do repo com o mesmo nome vale sobre o da
   org naquele repo). Nenhuma URL vai para YAML nem para o log.

   ```bash
   gh secret set HERMES_TEAMS_WEBHOOK --org acme --visibility all     # cola a URL
   gh secret set HERMES_TEAMS_CANAIS --org acme --visibility all < canais.json
   ```

3. Confira cada canal sem expor o valor no histórico do shell:

   ```bash
   read -rs HERMES_TEAMS_WEBHOOK && export HERMES_TEAMS_WEBHOOK
   read -rs HERMES_TEAMS_CANAIS && export HERMES_TEAMS_CANAIS
   hermes notificar teste --repositorio acme/loja                 # canal padrao
   hermes notificar teste --canal squad-loja                      # um canal nomeado
   hermes notificar teste --target loja-api --org hermes-org.yml  # o canal que o target usa
   ```

4. Os callers (`hermes init`) passam os secrets aos workflows reutilizáveis:

   ```yaml
   secrets:
     HERMES_ENTREGA_CHAVE: ${{ secrets.HERMES_ENTREGA_CHAVE }}
     hermes-token: ${{ secrets.HERMES_PAT }}   # reserva (ADR 0027)
     teams-webhook: ${{ secrets.HERMES_TEAMS_WEBHOOK }}
     teams-canais: ${{ secrets.HERMES_TEAMS_CANAIS }}   # só para canais nomeados
   ```

   Callers antigos continuam funcionando: sem `teams-webhook`, sem avisos; sem
   `teams-canais`, tudo vai para o `padrao`.

### Quem recebe o quê (YAML)

Mesma forma na org e no repo; o nível mais específico vence, campo a campo
(**org → repo → target/contexto**). Sem bloco, todos os eventos vão para o `padrao`.

```yaml
# hermes-org.yml: o padrão de todos os repos
notificacoes:
  teams:
    canal: plataforma                 # chave do HERMES_TEAMS_CANAIS (ou padrao)
    eventos: [aprovacao_pendente, promovido, falha, hotfix, rollback, release]

# hermes.yml de um monorepo
notificacoes:
  teams:
    canal: loja                       # o repo inteiro vai para "loja"...
    eventos: [aprovacao_pendente, falha, rollback]
    targets:                          # ...e cada target/contexto pode ir para outro canal
      pagamentos: {canal: squad-pagamentos}                  # contexto: pagamentos-*
      loja-api: {canal: squad-api, eventos: [falha, promovido]}
      loja-legado: {ligado: false}
```

- `ligado: false` desliga dali para baixo (na org: todos os repos; no repo: ele todo; no
  target: só ele). `canal` e `eventos` omitidos herdam do nível acima.
- A chave de `targets` é o **ID** de um target ou um **contexto** (prefixo do ID antes de
  `-`, ex.: `pagamentos` para `pagamentos-api` e `pagamentos-worker`). O ID exato vence. Chave
  que não casa com nenhum target do repositório é erro **CFG013**.
- Um aviso que toca vários targets (ex.: promoção de `loja-api` e `pagamentos-api`) vira um
  card por canal, cada um só com os seus targets. Mesmo canal = um card só.
- Na falha da `main`, os targets que falharam avisam os seus canais; gate do repositório inteiro
  ou execução sem relatório avisa o canal do repositório.
- Contrato estrito: `notificacoes` (e o campo `canal`) só entram no `hermes-org.yml` depois que
  **todos** os repos usarem um engine que os conheça; no `hermes.yml`, depois que o
  `engine.ref` do repo for essa versão.

Notificar nunca muda o resultado da entrega: sem secret, uma linha no log; canal sem webhook
vira `⚠ canal X sem webhook em HERMES_TEAMS_CANAIS` e o card vai para o `padrao` (se houver);
JSON inválido vira `⚠` (sem mostrar o valor); falha no envio (depois de uma nova tentativa em
429/5xx) vira aviso `⚠` na execução.

## Linha de manutenção (`release/<alvo>/X.Y`)

Corrige só a versão em produção (ADR 0026). Não há comando novo: `hermes ci`, `hermes status` e
`hermes promote` reconhecem o push e o PR para `release/...`.

```yaml
# hermes.yml (main)
ciclo:
  canais: [pull_request, merge_main, hotfix_pr]
  hotfix: {declarantes: [acme*plantao], aprovadores: [acme*lideres]}
  linhas_de_manutencao: true    # vazio herda governanca.linhas_de_manutencao da org
```

1. Caller com `push: branches: [main, 'release/**']` e `hermes setup org ORG --config F --apply`
   (cria o ruleset `hermes-linhas`).
2. A correção entra na main (branch `fix/...`). Anote o SHA do squash.
3. A linha nasce da tag: `git push origin 'api/v1.2.3^{commit}:refs/heads/release/api/1.2'`.
4. Cherry-pick e PR para a linha, com a governança da main no mesmo PR:

   ```bash
   git switch -c fix/login-1.2 origin/release/api/1.2
   git cherry-pick -x <sha-da-main>
   git checkout origin/main -- hermes.yml .github .hermes/waivers.yml
   git commit -m "chore: governança da main"     # só se algo mudou
   gh pr create --base release/api/1.2 --title "fix(api): corrige login [INC-123]" \
     --body "(cherry picked from commit <sha-da-main>)"
   ```

5. O merge publica a imagem (digest, etiqueta `sha-<sha12>`) e abre o PR urgente para a main, aprovado como
   hotfix. O merge dele cria a tag `api/v1.2.4` e o Release.

Arquivo de governança que existe na linha e não existe mais na main precisa ser apagado no PR
(`git rm`). As recusas são as regras LIN001 a LIN008 ([regras](regras.md)).

## `hermes apps`

Três Apps, cada um só com o que precisa:

| App (`--app`) | Nome padrão | Para quê | Onde instalar |
|---|---|---|---|
| `entrega` | Hermes Entrega | PRs de promoção, rollback e hotfix; tags e Releases | repos de produto; nunca o engine nem o `.github` |
| `governanca` | Hermes Governanca | `hermes setup org` | `.github` e os repos governados |
| `leitura` | Hermes Leitura | ler times e o `hermes-org.yml` no CI | só o `.github` |

```bash
hermes apps criar acme --config hermes-org.yml
hermes apps criar acme --config hermes-org.yml --prefixo "Acme CICD"       # Acme CICD Entrega...
hermes apps criar acme --config hermes-org.yml --nome entrega="Robo de Entrega"
hermes apps conferir acme --config hermes-org.yml
```

- O GitHub pede uma confirmação por App na criação e outra na instalação; não há API para isso.
- O nome de um App é **único no GitHub inteiro** e tem até 34 caracteres. Se estiver em uso, troque
  na própria tela de criação ou use `--prefixo`/`--nome`. Renomear depois não muda ID nem chave.
- As chaves ficam em `~/.hermes-apps/<org>/` (`0600`), nunca aparecem na tela e nunca são
  sobrescritas. App que já tem chave ali é pulado.
- **Criação interrompida.** O retorno do GitHub é guardado antes de ser trocado pela chave: rode o
  `criar` de novo em até uma hora e ele termina, sem outro App. Se a chave se perdeu (código já usado
  ou vencido), o comando para e explica: gere uma chave na página do App e use `registrar`.
- **App que já existe** (criado à mão, chave perdida, outra máquina):
  `hermes apps registrar acme --config hermes-org.yml --app entrega --id 123 --pem chave.pem`. A chave
  só é gravada depois de o GitHub confirmar o App e a org. App já registrado nunca é trocado.
- **Renomear:** troque o nome na página do App (o GitHub não tem API para isso) e rode `registrar` sem
  `--id`, que atualiza o nome gravado. ID, chave e instalações não mudam.
- `conferir` reprova permissão ou repositório a mais ou a menos, instalação em todos os
  repositórios e instalação suspensa. Requer `openssl`.

## `hermes setup org`

```bash
export GH_TOKEN=$(gh auth token)
hermes setup org <org> --config hermes-org.yml            # plano (dry-run)
hermes setup org <org> --config hermes-org.yml --apply    # aplica o mesmo plano
```

Em cada repositório, deixa só o squash ligado, com o título e o corpo do PR como mensagem
(`PR_TITLE`/`PR_BODY`, ADR 0016), além de auto-merge e apagar a branch depois do merge.
O GitHub só apaga a branch de PR **mergeado**: a de PR fechado sem merge é o Hermes que apaga, ao
fechar o PR e, na entrega seguinte do mesmo destino, as `hermes/*` que sobraram (ADR 0028).
O comando é idempotente. Repos vazios ou inexistentes são pulados. Valores de secrets nunca
passam pelo Hermes: ele confere se a chave de cada App existe no environment e mostra o que falta
(`pendente`). Veja [GitHub Apps](apps.md).

- **Não destrutivo numa org que já tem conteúdo** (v0.46.0):
  - as mudanças no `.github` sempre saem num PR (`hermes/governanca`), nunca direto na branch
    padrão (só um `.github` ainda vazio recebe os arquivos direto). Um arquivo que já existe no
    mesmo caminho e não foi gerado pelo Hermes (os workflows trazem `# Gerado por hermes setup
    org` na primeira linha; o `hermes-org.yml` precisa ser válido) não é tocado: vira `pendente`,
    para mesclar à mão. A branch do PR só recebe commits normais, nunca forçados; se o PR aberto
    tem commit de outra pessoa, ou a branch sobrou de um PR fechado, o Hermes abre outro PR em
    `hermes/governanca-<sha7>`;
  - `governanca.ruleset_org: false` deixa a proteção do `.github` com a org: o Hermes não cria
    nem altera o ruleset `hermes-org`. Ruleset de outro nome nunca é tocado;
  - nos environments `hermes-governanca` e `hermes-entrega`, revisores e espera que já existam
    ficam (o plano avisa: eles travam a automação e só um admin os tira), e só sai política de
    deploy que o Hermes cria (a branch padrão, `release/*`, `release/*/*`); as outras ficam e
    viram `pendente`;
  - o plano mostra cada escrita com o antes → depois (variables, merge, environments, rulesets,
    `+N -M linhas` nos arquivos). No workflow `hermes-governanca`, o mesmo vai para o resumo do
    job.
- `permitir_pat: false`: antes de publicar, o plano marca como `recusado` cada repo sem App pronta
  (e o `.github` sem a App Hermes Governança). O `--apply` recusa tudo (código 3), salvo
  `--sem-pat-mesmo-assim`. Depois de publicado, o comando só aceita token de App.

Com as linhas de manutenção ligadas (`governanca.linhas_de_manutencao` ou o `hermes.yml` do repo),
o plano inclui o ruleset `hermes-linhas` em `release/**`. Desligar não o remove.

Com `governanca.quebra_vidro.time`, o ruleset `hermes-main` ganha esse time como único bypass, e
o plano avisa (`pendente`) se o time não existe ou se falta o caller da auditoria num repositório.
Veja [quebra-vidro](quebra-vidro.md).


## `hermes org simular` (CI do `hermes-org.yml`)

O `hermes-org.yml` não passa pelos anéis: vale em todos os repositórios no merge (ADR 0036, §5).
Antes do merge, a simulação mostra o efeito da config nova em cada repositório que usa o Hermes.

```bash
export GH_TOKEN=$(gh auth token)      # precisa ler o conteúdo dos repositórios da org
hermes org simular --org <org> --antes origin/main:hermes-org.yml --depois hermes-org.yml
hermes org simular --org <org> --antes hoje.yml --depois proposto.yml --json --saida sim.json
```

`--antes` aceita um caminho ou `revisão:caminho` (lido do clone em `--repo`). Para cada
repositório com `hermes.yml` (os que só chamam o engine, como o `.github`, ficam fora da conta):

| Resultado | Quando |
|---|---|
| **ficaria vermelho** | Erro novo, certo: o `hermes.yml` ou um waiver deixa de valer com a org nova (POL001, WAI00x), ou o engine fixado no repositório não conhece um campo do arquivo novo (contrato estrito: todo PR para com erro de config). Ou estimado: `trunk.modo` vira `block` e algum PR que entrou na main nos últimos 30 dias teria sido reprovado por TBD001/TBD002 |
| muda | A política efetiva muda (nível/modo de segurança, gates, trunk, banco, aprovadores, confirmação da implantação, linhas de manutenção, anel do engine, governança). "Pode ficar vermelho (não estimado)" marca o que passa a bloquear sem estimativa: gates, TBD003 e DB001–DB005 |
| igual | Nada muda. "Já vermelho hoje" aponta o erro que já existe com a org atual |

Cada linha diz `campo: antes → depois`, o que **afrouxa** (a mesma regra do GOV010, mais a
segurança abaixo do que valia) e o assunto que **aperta**. O resumo segue o formato
`N repositórios: X ficariam vermelhos, Y mudam de comportamento, Z iguais`, e uma seção recolhível
lista os campos do `hermes-org.yml` que mudam.

A estimativa do trunk lê, pela API, os commits da main dos últimos 30 dias (até 60 PRs por
repositório): o tamanho de cada um (sem os arquivos ignorados) e, se o token puder ler PRs, a
idade da branch. Sem leitura, o resultado diz "não estimado".

### No PR do `.github`

O template `org-config-ci.yml.tmpl` vai para `.github/workflows/hermes-org-simular.yml` do repo
`.github`, com a mesma tag no `uses` e no `engine-ref` (`@@ENGINE_REPO@@`/`@@ENGINE_REF@@`). No PR
que muda o `hermes-org.yml`, ele chama o workflow reutilizável `org-simular.yml` do engine, que:

1. lê os repositórios com a App Hermes Leitura (só `contents: read`, na org inteira); sem ela,
   com o PAT de reserva (`HERMES_PAT`);
2. roda `hermes org simular --antes <base do PR>:hermes-org.yml --depois hermes-org.yml
   --comentar`: o arquivo novo inválido reprova o check (código 2);
3. cria ou atualiza **um** comentário no PR (marcador `<!-- hermes:org-simular -->`) com o
   `GITHUB_TOKEN` do próprio PR. Nenhum código do PR roda: o arquivo é só dado.

## `hermes bump` (saída em anéis)

Cada repositório fixa a versão exata do engine (`engine.ref` no `hermes.yml` e o
`@hermes/vX.Y.Z` do caller). Não existe tag móvel: uma versão nova chega aos times **por PR**, um
anel de cada vez (ADR 0036).

```bash
export GH_TOKEN=$(gh auth token)
hermes bump --org <org> --dry-run                           # plano: repo, anel, de → para, quando
hermes bump --org <org>                                     # abre os PRs dos anéis que chegaram
hermes bump --org <org> --versao hermes/v1.4.0 --dry-run    # outra versão (padrão: a maior estável)
hermes bump --org <org> --reverter hermes/v1.4.0            # volta atrás em quem mergeou
```

```text
Hermes hermes/v1.4.0 (tag de 01/12/2026):
  pagamentos-api               anel 0  hermes/v1.3.2 → hermes/v1.4.0  devido desde 01/12/2026
  loja-web                     anel 1  hermes/v1.3.2 → hermes/v1.4.0  aguardando: o anel 1 recebe em 04/12/2026
  relatorios                   anel 2  hermes/v1.4.0  em dia
dry-run: nenhum PR aberto
```

### Os anéis no `hermes-org.yml`

```yaml
hermes:
  aneis:                      # anel -> repositórios (só o nome)
    0: [sandbox-a, sandbox-b] # no dia da tag
    1: [loja-web, catalogo]   # times voluntários
  anel_padrao: 2              # quem não foi listado
  espera_dias_uteis: {1: 3, 2: 5}   # dias úteis depois do anel ANTERIOR (padrão)
  automerge: false            # true: o PR entra sozinho com o Hermes CI verde
  segurar: false              # true: nenhum PR de bump
```

- Com o padrão, o anel 1 recebe na tag + 3 dias úteis e o anel 2 na tag + 8.
- **Dia útil é de segunda a sexta. Não há calendário de feriados**: um feriado conta como dia
  útil. Para mais folga, aumente a espera ou segure a saída.
- O dia da versão é a publicação da Release do engine; sem Release, a data da tag.
- A saída em anéis só leva versão estável (`hermes/vX.Y.Z`); `-rc.N` nunca sai sozinha.
- Só adicione o bloco depois que todos os repositórios usarem um engine que o conheça (o
  contrato é estrito).

### O que o PR faz

- Branch `hermes/bump-X.Y.Z` (o prefixo `hermes/` isenta das regras trunk-based) e título
  `chore(hermes): engine hermes/vA → hermes/vB` (`chore` não muda a versão do repositório).
- Troca só as linhas da versão: `engine.ref` no `hermes.yml`, e o `uses: <engine>/...@` e o
  `engine-ref:` dos workflows que chamam o engine. Comentários e o resto do arquivo ficam.
- O corpo diz o que mudou no engine (link da Release, se houver, e da comparação entre as tags) e
  como voltar atrás (reverter o PR).
- Usa versão "mais antiga em uso": se o `hermes.yml` e um caller divergem, o PR alinha os dois.
- **Idempotente**: o PR aberto é atualizado; o mergeado fica; o fechado sem merge (o time
  recusou) **não** é reaberto. Um PR de bump de outra versão ainda aberto é fechado: o novo o
  substitui.
- `automerge: true` liga o auto-merge (squash) no PR; sem a opção, o merge é do time.

### Segurar a saída

Um incidente no anel segura os seguintes (ADR 0036). O `hermes bump` não abre nada, mostra o
plano e diz por quê, enquanto houver:

- `hermes.segurar: true` no `hermes-org.yml`; ou
- uma **issue aberta com a etiqueta `hermes-segurar-anel`** no `.github` da org ou no repositório
  do engine.

Feche a issue quando sair a correção (PATCH), que recomeça do anel 0.

### Voltar atrás

`hermes bump --reverter hermes/vX.Y.Z` abre, em cada repositório que **mergeou** o PR
`hermes/bump-X.Y.Z` e ainda está nessa versão, o PR `hermes/reverter-bump-X.Y.Z` com a versão
anterior (lida do PR de bump). Não espera anel nem trava. Depois dele, o `hermes bump` não oferece
de novo essa versão naquele repositório. Repositório que já foi adiante é pulado com o motivo.

### Token

O token precisa escrever conteúdo e PRs **e alterar workflows** (`.github/workflows`) nos
repositórios. A App Hermes Governança tem essas permissões nos repositórios em que foi instalada;
o PAT de reserva vale salvo `governanca.permitir_pat: false` (mesma política do
`hermes setup org`). PR aberto com token de App dispara o `Hermes CI`; com o `GITHUB_TOKEN` não.
Com `--dry-run`, basta leitura.

### Rodar todo dia a partir do `.github`

O engine não traz um workflow agendado. A org cria um no repositório `.github`, no mesmo molde do
`hermes-governanca`:

```yaml
# .github/workflows/hermes-bump.yml (no repositório .github da org)
name: hermes-bump
on:
  schedule:
    - cron: "23 12 * * 1-5"   # dias úteis, 09:23 em Brasília
  workflow_dispatch:
permissions:
  contents: read
jobs:
  bump:
    runs-on: ubuntu-latest
    environment: hermes-governanca   # onde mora a chave da App Hermes Governança
    steps:
      - id: app
        uses: actions/create-github-app-token@<sha> # vX.Y.Z
        with:
          client-id: ${{ vars.HERMES_GOVERNANCA_CLIENT_ID }}
          private-key: ${{ secrets.HERMES_GOVERNANCA_CHAVE }}
          owner: ${{ github.repository_owner }}
      - uses: astral-sh/setup-uv@<sha> # vX.Y.Z
      # Checkout do engine: funciona com ele privado ou interno (o token da App lê o engine).
      - uses: actions/checkout@<sha> # vX.Y.Z
        with:
          repository: <org>/hermes-engine
          ref: hermes/vX.Y.Z
          path: .hermes-engine
          token: ${{ steps.app.outputs.token || github.token }}
          persist-credentials: false
      - run: uvx --from ./.hermes-engine hermes bump --org "$HERMES_ORG"
        env:
          GH_TOKEN: ${{ steps.app.outputs.token }}
          GITHUB_TOKEN: ${{ github.token }}
          HERMES_ORG: ${{ github.repository_owner }}
```

Rodar duas vezes no mesmo dia não duplica nada. Para pausar, use a etiqueta
`hermes-segurar-anel`, não desligue o workflow: assim fica registrado por quê.
