# Arquitetura do Hermes

## Princípio

**O orquestrador é fino; a lógica mora no engine.** O GitHub Actions só dispara e mostra.
Tudo o que decide (o que rodar, se passa, para onde promover) é código Python testável. Esse
código roda igual no laptop e no CI.

```
 evento (PR, merge, dispatch)
        │
        ▼
 GitHub Actions ── caller fino (um arquivo por repo)
        │            └─ uses: <org>/hermes-engine/.github/workflows/ci.yml@hermes/vX.Y.Z
        ▼
 hermes CLI / funções Dagger      ← todo o comportamento
        │
        ├─ services/    casos de uso
        ├─ contracts/   lê hermes.yml (da branch BASE), hermes-org.yml, waivers
        ├─ domain/      plano, níveis/gates, política "só endurece", versão
        └─ adapters/    git, GitHub, registry, Dagger (contêineres por stack)
        │
        ▼
 hermes-report.json ──► resumo do job · comentário do PR · portal · CLI
```

## Camadas

| Camada | Pode importar | Responsabilidade |
|---|---|---|
| `entrypoints/` | services, adapters, contracts, domain | CLI e funções Dagger, só parse de argumentos e saída |
| `services/` | adapters, contracts, domain | Casos de uso (`plan`, `validate`, `init`, `doctor`) |
| `adapters/` | contracts, domain | IO: arquivos, YAML estrito, git, GitHub, registry, Dagger |
| `contracts/` | domain | Modelos pydantic de fronteira; fonte dos JSON Schemas |
| `domain/` | nada do Hermes, só stdlib | Regras puras, testáveis em milissegundos |

A direção das importações é verificada pelo `import-linter` em todo PR.

## Contratos

| Arquivo | Onde vive | Schema |
|---|---|---|
| `hermes.yml` v2 | raiz de cada repo | `schemas/hermes.schema.json` |
| `hermes-org.yml` | repo `.github` da org | `schemas/hermes-org.schema.json` |
| `.hermes/waivers.yml` | cada repo | `schemas/hermes-waivers.schema.json` |
| `hermes-report.json` | artefato de cada execução; inclui `security` efetivo, `sbom`, `smoke` e `delivery` | `schemas/hermes-report.schema.json` |
| `hermes-origem.yaml` | ao lado de cada overlay: commit, execução e assinatura do build do digest, a versão SemVer, o hash de conteúdo, a imagem de migração do mesmo build (`banco`, ADR 0037) e, em produção, a candidata que o trouxe; acompanha o digest na promoção e no rollback | `domain/promotion.py` (`Origin`) |
| `infra/releases/` | candidatas e aceites (imutáveis) | `domain/release.py` |

O YAML é lido no modo estrito: sem âncoras e aliases, sem chaves duplicadas, sem chaves
desconhecidas e com limite de tamanho.

## Configuração em camadas: "só endurece"

```
hermes-org.yml (piso)  ──►  hermes.yml do repo (pode subir)  ──►  efetivo
```

O repositório pode pedir mais rigor que a org, nunca menos. Pedir menos não rebaixa nada: o
piso continua valendo e um achado de política **não dispensável** (`POL001`) é emitido.

## Níveis de segurança

Cada nível é um superconjunto do anterior.

| Gate | wood | bronze | silver | gold |
|---|---|---|---|---|
| compliance | block | block | block | block |
| secrets | block | block | block | block |
| sast | – | block | block | block |
| test | – | block | block | block |
| build | block | block | block | block |
| vulnerability | – | – | block | block |
| signature | – | – | block | block |
| sca | – | observe | block | block |
| sbom | – | observe | observe | block |
| dast | – | – | observe | block |

`seguranca.modo` (`observe`, `warn` ou `block`) permite adotar aos poucos. Fora do modo
`block`, os gates que bloqueariam deixam de bloquear, **exceto `compliance` e `secrets`**, que
bloqueiam sempre:
- **`warn`:** a falha vira aviso no resumo do PR (exigência `warn`, achado `warn`).
- **`observe`:** a falha só fica registrada como informação (exigência `observe`, achado `info`).

O gate `build` constrói a imagem de cada target afetado **sem publicar** em PR, fila de merge e
dispatch. No push da main a imagem é publicada como antes (ADR 0021).

## Gates que ninguém consegue contornar

1. **Um único required check: `Hermes CI`.** O veredito vem do plano esperado. Check ausente,
   pulado sem motivo ou com zero testes reprova. O agregador roda sempre, porque um job
   pulado conta como aprovado no GitHub. Cada gate roda no seu job (ADR 0032): **Política**
   decide quais rodam, e **Relatório** junta as partes e reprova se um gate esperado não
   entregou a dele.
2. **Governança lida da branch base.** Em PRs, `hermes.yml`, waivers e política vêm da base.
   Um PR não consegue afrouxar o próprio gate.
3. **Waivers** têm dono, justificativa e validade (até `max_dias` da org) e precisam entrar
   num PR próprio. `secrets` e `critical-vuln` nunca podem ser dispensados.
4. **Rulesets** aplicados por `hermes setup org`: PR obrigatório, code owners, histórico
   linear, squash, merge queue, sem bypass.
5. **Promoção** só para o ambiente seguinte, sempre por digest e por PR. Produção exige
   candidata e aprovação de outra pessoa.

## Ciclo de entrega

```
PR ─► Política ─► um job por gate (segredos, SAST, testes, build...) ─► Relatório ─► Hermes CI ─► merge queue ─► main
main ─► build único ─► imagem por digest ─► PR promover dev
dev ─► smoke ─► PR homolog ─► smoke ─► candidata vX.Y.Z-rc.N ─► PR prod (aprovação)
prod ─► liberar (tag vX.Y.Z, release) │ falha ─► PR de rollback (digest anterior)
```

As tags nunca são reescritas, e o mesmo digest atravessa todos os ambientes. A promoção também
pode ser pedida à mão (workflow `hermes-promover`, pelo Actions ou pelo portal): ela abre o
mesmo PR da cadeia, com os mesmos gates (ADR 0019).

Correção urgente usa o **hotfix** (ADR 0020): PR de branch `hotfix/<nome>` para a `main` e,
depois do merge, um PR urgente que leva só os targets corrigidos para produção, com aprovação
de hotfix e pós-mortem obrigatório.

Para corrigir só a versão em produção, sem levar o que a `main` ainda não liberou, há a **linha de
manutenção** `release/<alvo>/X.Y` (ADR 0026, desligada por padrão): cherry-pick de correções já
na `main`, só PATCH, governada pela `main` e entregue pelo mesmo PR urgente do hotfix.

Cada passo pode virar um aviso no canal do time no Microsoft Teams (aprovação pendente,
promovido, falha, hotfix, rollback, release), por webhook guardado como secret
`HERMES_TEAMS_WEBHOOK` (ADR 0024).
