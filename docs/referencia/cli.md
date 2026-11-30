# Referência do CLI `hermes`

Todos os comandos aceitam `--repo DIR` (padrão: diretório atual) e `--org hermes-org.yml`, que
define os pisos de segurança, os limites de waiver e o engine da org.

| Comando | O que faz | Precisa de Docker? |
|---|---|---|
| `hermes validate` | Valida `hermes.yml`, `.hermes/waivers.yml` e o piso da org | não |
| `hermes plan --base REV [--head REV] [--why] [--json]` | Diz quais alvos rodam, em que ordem e por quê | não |
| `hermes init [--produto X] [--engine-repo O/R] [--engine-ref hermes/vX.Y.Z] [--registry R] [--nivel N] [--modo M] [--dry-run]` | Cria `hermes.yml`, `waivers.yml`, os callers e, com registry (flag ou `--org`), a base do Kustomize (Deployment) de cada target com Dockerfile. O produto vem do `hermes.yml` existente. Nunca sobrescreve | não |
| `hermes doctor` | Checklist: git, contratos, caller alinhado ao engine, caller da promoção sob demanda (aviso), alvos | não |
| `hermes ci [--report F] [--engine-ref R]` | No CI: lê o evento (`GITHUB_*`), valida, planeja, grava `hermes-report.json` e o resumo do job. Local: `--base/--head` | não |
| `hermes promote [--report F]` | Em push confiável: abre o PR de promoção (primeiro ambiente com digests novos, o seguinte após merge de uma promoção, ou a candidata antes da produção). Roda o smoke. Grava `smoke` e `delivery` no relatório. Requer `HERMES_TOKEN` | não |
| `hermes promote --ambiente X [--target T] [--motivo M]` | Promoção sob demanda (workflow `hermes-promover`): abre para o ambiente X o mesmo PR da cadeia automática, com os digests do ambiente anterior (`promove_de`). Veja abaixo. Requer `HERMES_TOKEN` | não |
| `hermes rollback --ambiente X [--target T] [--motivo M]` | Abre o PR que devolve o ambiente ao digest anterior (histórico do overlay). Requer `HERMES_TOKEN` | não |
| `hermes status` | Publica o commit status `Hermes CI` a partir de `NEEDS_JSON` (job pulado = falha) | não |
| `hermes comment [--report hermes-report.json]` | Cria ou atualiza o comentário do Hermes no PR com o relatório (em `pull_request` e `pull_request_review`, para refletir aprovações; exige `HERMES_TOKEN`; nunca reprova) | não |
| `hermes setup org ORG --config hermes-org.yml [--apply]` | Aplica arquivo da org, variables, rulesets e Environments. Sem `--apply`, só mostra o plano. Requer `GH_TOKEN` | não |
| `hermes politicas auditar --org ORG --catalogo catalogo.yml --regras policy/ --saida DIR [--apenas-coletar] [--opa container\|local]` | Coleta o estado da org (só leitura) e avalia as políticas no OPA (ADR 0023). Sai com 0 mesmo com regras não conformes. Requer `GH_TOKEN` | não |
| `hermes notificar teste [--org F] [--repositorio O/R]` | Manda um card de exemplo ao webhook do Teams (`HERMES_TEAMS_WEBHOOK`) para validar a configuração (ADR 0024). Sem a variável sai com 2; falha no envio sai com 4 | não |
| `hermes-schemas export\|check\|validate` | Gera, confere e valida os contratos | não |

## `hermes plan`

- A config, os waivers e a política vêm de `--base` (ADR 0003). O head só fornece o diff.
- Um clone raso (`fetch-depth: 1`) **falha** com código 4. Use `fetch-depth: 0`.
- `--json` produz a seção `plan` do `hermes-report.json`.

Como cada arquivo alterado é classificado:

| Arquivo alterado | Efeito |
|---|---|
| `hermes.yml`, `.hermes/*`, `.github/*`, `global.json`, `Directory.*.props`, `nuget.config` | todos os alvos |
| dentro de um alvo | esse alvo (o mais profundo) e todos os seus dependentes |
| raiz de bounded context (`apps/<categoria>/<bc>/`, fora dos subtargets) | todos os subtargets do contexto |
| `docs/*`, `*.md`, `LICENSE`, `infra/*`, `observability/*` | nenhum alvo |
| qualquer outro (não mapeado) | todos os alvos (conservador) |

Os alvos são descobertos pelos marcadores de cada stack:

IDs seguem o padrão de monorepo:

| Onde | ID |
|---|---|
| `apps/<categoria>/<target>/` | `<target>` |
| `apps/<categoria>/<bc>/<sub>/` | `<bc>-<sub>` |
| `shared/libraries/<lib>/` | `<lib>` |
| outro caminho | caminho com `-` (compatibilidade) |

IDs repetidos são erro. O mesmo ID é usado em imagens, overlays (`infra/kubernetes/kustomize/<id>/`) e checks.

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

O que acontece:

- O Hermes lê os digests que estão hoje no overlay do ambiente de origem (`promove_de`) e
  compara com os do destino.
- Destino comum: abre `hermes: promover <X> (<sha7>)`, com auto-merge se o destino for
  `automatico`.
- Destino com `producao: true`: abre `hermes: candidata <N> para <X>` e grava a etiqueta
  `rc.<N>`, igual à cadeia.
- Já existe um PR aberto para o mesmo destino? Se for do mesmo commit, ele é atualizado no
  lugar. Se for de outro commit, o novo PR o substitui (o antigo é fechado com
  `hermes:substituido`).

| Saída | Quando |
|---|---|
| 0 | PR aberto ou atualizado; ou "nada a promover" (destino já tem os mesmos digests), com aviso |
| 2 | Ambiente não existe, não tem `promove_de` ou o target não tem imagem na origem |
| 3 | Ambiente em `ciclo.entrega.pausar` |
| 4 | Sem `HERMES_TOKEN` ou falha na API do GitHub |

Caller gerado pelo `hermes init` (`.github/workflows/hermes-promover.yml`):

| Input | Obrigatório | O que é |
|---|---|---|
| `ambiente` | sim | Ambiente de destino |
| `target` | não | Target (vazio = todos) |
| `motivo` | não | Motivo, vai para o PR |

Ele chama o workflow reutilizável `<engine>/.github/workflows/promote.yml@hermes/vX.Y.Z`. Os
inputs chegam ao comando por variável de ambiente, nunca colados no shell.

## Códigos de saída

0 passou · 1 check falhou · 2 config inválida · 3 bloqueado por política · 4 infraestrutura.

## `hermes politicas auditar`

```bash
export GH_TOKEN=$(gh auth token)
hermes politicas auditar --org acme --catalogo catalogo.yml \
  --regras ../hermes-politicas/policy --saida auditoria/
```

Só faz chamadas GET. Grava `auditoria/estado.json` (o estado da org, contrato v1) e
`auditoria/conformidade.json` (o relatório do OPA, como veio) e mostra um resumo: quantas
regras em cada status e, por domínio, as não conformes. Nenhuma regra mora no Hermes: o
catálogo e as checagens Rego vêm do repositório de políticas (ADR 0023).

- `--apenas-coletar`: só grava o `estado.json`.
- `--opa container` (padrão): OPA 1.x numa imagem fixada por digest, via Dagger.
  `--opa local`: usa o `opa` do PATH (offline).
- O que o token não consegue ler vira `null` no estado ("não foi possível verificar").
- Sai com 0 mesmo com regras não conformes; falha do GitHub ou do OPA sai com 4.

## Notificações no Teams

O Hermes avisa num canal do Teams o que acontece na entrega (ADR 0024). Eventos:
`aprovacao_pendente`, `promovido`, `falha`, `hotfix`, `rollback` e `release`.

1. No canal, crie um webhook (Workflows → "Post to a channel when a webhook request is
   received") e copie a URL.
2. Guarde a URL como secret **da org** `HERMES_TEAMS_WEBHOOK` (um secret do repo com o mesmo
   nome manda aquele repo para outro canal). A URL nunca vai para YAML nem para o log.
3. Confira o webhook sem expor o valor no histórico do shell:

   ```bash
   read -rs HERMES_TEAMS_WEBHOOK && export HERMES_TEAMS_WEBHOOK
   hermes notificar teste --repositorio acme/loja
   ```

4. Os callers (`hermes init`) passam o secret aos workflows reutilizáveis:

   ```yaml
   secrets:
     hermes-token: ${{ secrets.HERMES_PAT }}
     teams-webhook: ${{ secrets.HERMES_TEAMS_WEBHOOK }}
   ```

   Repos com callers antigos continuam funcionando, só sem avisos.

Sem bloco no YAML, todos os eventos são avisados. Para escolher (org) ou trocar/desligar (repo):

```yaml
# hermes-org.yml (só depois que os repos usarem um engine que conheça o campo)
notificacoes:
  teams:
    eventos: [aprovacao_pendente, falha, hotfix, rollback, release]

# hermes.yml de um repo
notificacoes:
  teams:
    ligado: false        # ou: eventos: [falha]
```

Notificar nunca muda o resultado da entrega: sem secret, uma linha no log; falha no envio
(depois de uma nova tentativa em 429/5xx) vira aviso `⚠` na execução.

## `hermes setup org`

```bash
export GH_TOKEN=$(gh auth token)
hermes setup org <org> --config hermes-org.yml            # plano (dry-run)
hermes setup org <org> --config hermes-org.yml --apply    # aplica o mesmo plano
```

Em cada repositório, deixa só o squash ligado, com o título e o corpo do PR como mensagem
(`PR_TITLE`/`PR_BODY`, ADR 0016), além de auto-merge e apagar a branch depois do merge.
O comando é idempotente. Repos vazios ou inexistentes são pulados. Valores de secrets nunca
passam pelo Hermes: o comando só confere se `HERMES_PAT` existe e mostra como criá-lo.
