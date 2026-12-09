# Catálogo de regras

| Regra | Severidade | Dispensável | Quando |
|---|---|---|---|
| CFG001 | block | não | contrato inválido (campo, tipo, chave desconhecida) |
| CFG002 | block | não | `hermes.yml` ausente |
| CFG010 | block | não | overlay alterado (ou de produção cujo render muda) não renderiza (`kustomize build`) ou falha no `kubeconform -strict` |
| CFG011 | block | não | imagem de overlay sem `digest: sha256:...` ou com tag. Em produção, qualquer imagem do **render** que muda (contêiner, init, volume, CronJob...) sem digest, com tag ou fora do `registry` da org (ADR 0029) |
| CFG012 | block | não | target do plano com Dockerfile sem `infra/kubernetes/kustomize/<alvo>/base/kustomization.yaml` (a promoção geraria overlay que não renderiza) |
| CFG013 | block | não | `notificacoes.teams.targets` no `hermes.yml` com chave que não é ID de target nem contexto (prefixo do ID antes de `-`) do repositório |
| CFG014 | warn | — | ambiente com `smoke: true` e nenhum target do repositório com check em `alvos.smoke`: o smoke passa sem testar nada (ADR 0010) |
| CFG015 | block | não | overlay que não dá para conferir: mais de um `kustomization` (ou outro nome) na pasta, em qualquer ambiente; em produção, também campo fora da lista, referência remota, fora do repositório ou da pasta, link simbólico ou submódulo (ADR 0029) |
| POL001 | block | não | `seguranca` abaixo do piso da org |
| CMT001 | block | não | título do PR (vira o assunto do squash e a versão; o corpo do PR vira o corpo) fora de Conventional Commits; PRs do próprio Hermes (branch `hermes/`) ficam de fora. O título do botão *Revert* do GitHub (`Revert "<título válido>"`, inclusive revert de revert) vale: na versão ele conta como `revert` (PATCH se mudou o conteúdo do target; o tipo de dentro não conta) |
| TBD001 | warn/block | sim (`branch-longa`) | branch de vida longa: o commit mais antigo do PR (data de autoria) tem mais de `trunk.branch_idade_max_dias` (padrão 3). Só em PR para a branch padrão; fora: PRs `hermes/*` e de `hotfix/*` (ADR 0035) |
| TBD002 | warn/block | sim (`pr-grande`) | PR grande: linhas acrescentadas + removidas desde o ancestral comum, sem binários e sem `trunk.ignorar` (padrão: `**/*.lock`, `**/package-lock.json`, `**/pnpm-lock.yaml`, `**/packages.lock.json`, `**/go.sum`, `**/generated/**`; a lista do repo substitui a padrão), acima de `trunk.pr_linhas_max` (padrão 400). Só em PR para a branch padrão; fora: PRs `hermes/*` (ADR 0035) |
| TBD003 | warn/block | sim (`main-vermelha`) | main vermelha: o último `Hermes CI` decidido nos 10 commits mais recentes da main falhou, e o título do PR não é `fix`/`revert` (nem o `Revert "..."` do botão do GitHub). Diz desde qual commit e o `git revert` que destrava; se o culpado é um commit do Hermes (promoção que não implantou, DPL001), aponta os PRs de código que a promoção levou, porque reverter a promoção deixa a causa na `main`. O job `politica` lê os status com `statuses: read`; se a leitura falhar, não avalia. Severidade de `trunk.main_vermelha` (ADR 0035) |
| DB001 | warn/block | sim (`changeset-alterado`) | changeSet alterado: um changeSet (`id` + `author` + arquivo) que já existia no ancestral comum com a base mudou o que o checksum do Liquibase enxerga (as mudanças; `comment`, `preConditions`, `rollback`, `validCheckSum`, `modifySql` e espaços não contam). Também vale para o arquivo de `sqlFile` alterado que um changeSet já existente usa. Fora: `runOnChange="true"` e `validCheckSum`. Severidade de `banco.regras` (ADR 0037) |
| DB002 | warn/block | sim (`sem-rollback`) | changeSet novo sem rollback (`<rollback>`, `rollback:` ou `--rollback`; o vazio vale) com mudança que o Liquibase não desfaz sozinho. Desfaz sozinho: `addColumn`, `addDefaultValue`, `addForeignKeyConstraint`, `addLookupTable`, `addNotNullConstraint`, `addPrimaryKey`, `addUniqueConstraint`, `createIndex`, `createSequence`, `createTable`, `createView`, `dropNotNullConstraint`, `renameColumn`, `renameSequence`, `renameTable`, `renameView`, `tagDatabase`, `empty`, `output`; qualquer outra (`sql`, `sqlFile`, `dropTable`, `update`, `delete`, `loadData`...) precisa de rollback escrito (ADR 0037) |
| DB003 | warn/block | sim (`destrutivo`) | changeSet novo ou alterado destrutivo (`dropTable`, `dropColumn`, `modifyDataType`, ou SQL do `sql`, do SQL formatado ou do arquivo de `sqlFile` com `DROP`/`TRUNCATE`) fora do label `pos`: roda antes da aplicação nova, que ainda lê o que ele apaga. Pede a aprovação do time de banco (CODEOWNERS em `infra/database/`); a correção é expandir e contrair, apagando na versão seguinte com `labels="pos"` (ADR 0037) |
| DB004 | warn/block | sim (`fora-da-pasta`) | changelog de `infra/database/liquibase/<target>/` com `include`, `includeAll` ou `sqlFile` de fora da pasta do target: a imagem de migração leva só a pasta dele, e num banco compartilhado cada target é dono dos seus objetos (ADR 0037) |
| DB005 | warn/block | não | arquivo `.xml`, `.yaml`/`.yml`, `.json` ou `.sql` formatado em `infra/database/liquibase/` que se diz changelog e não pôde ser lido (XML inválido, com `DOCTYPE`/`ENTITY`, YAML inválido). XML que não é `databaseChangeLog` e SQL sem `--liquibase formatted sql` não são changelog e ficam fora |
| DB006 | warn | — | target implantável com `infra/database/liquibase/<target>/` e `banco.modo` diferente de `desligado`, sem `banco.imagem_base` (org ou `hermes.yml`): a imagem de migração `<registry>/<repositório>/<target>-banco` não é construída e a promoção leva só a aplicação. Em qualquer evento, no job `politica` (ADR 0037) |
| DB007 | warn | — | overlay de produção cujo render mudou tem os Jobs do componente `liquibase` (label `hermes/banco`) e não tem o marcador `<target>-banco-versao` (PodTemplate com `hermes/banco: versao`): cópia antiga do componente. Os Jobs são hooks do Argo CD, fora da comparação; sem o marcador, uma promoção que só troca o digest de `<target>-banco` ou o PR que inclui o componente deixa a Application `Synced`, e a migração não roda. Atualize a cópia em `infra/kubernetes/components/liquibase/` (ADR 0037) |
| GOV001 | info | — | primeiro `hermes.yml` do repositório: o PR usa a versão dele mesmo; depois do merge, vale a da main |
| GOV002 | warn | — | `hermes ci` num repositório fora de `governanca.repositorios` do `hermes-org.yml`: sem ruleset com o check obrigatório `Hermes CI`, ambientes, auto-merge e squash com o título do PR. Peça ao time da plataforma para incluir o repositório e rodar `hermes setup org --apply`. Só aparece com o `hermes-org.yml` disponível; nunca bloqueia |
| GOV008 | block | não | o PR adiciona waiver junto com outras mudanças |
| GOV009 | block | não | o PR afrouxa `seguranca` em relação à base |
| GOV010 | block | não | o PR afrouxa o `ciclo` do `hermes.yml` ou liga/renova o `modo_dev` sem a aprovação de um `aprovadores_padrao` da org no próprio PR (nem o autor, nem quem empurrou commit). Só o modo dev da org permite a etiqueta do autor. Lista completa no ADR 0030 |
| WAI001 | warn | não | waiver expirado |
| WAI002 | block | não | validade do waiver acima de `waivers.max_dias` da org |
| WAI004 | block | não | waiver com `criado` no futuro (data UTC). Como `criado` não passa de hoje, o limite de `max_dias` vale também a partir de hoje |
| WAI003 | block | não | waiver para regra que nunca pode ser dispensada |
| ACE001 | block | não | PR da candidata sem aceite (UAT) de quem pode aceitar (nem o autor, nem quem participou da entrega, ADR 0030) |
| REL001 | block | não | o PR altera ou remove arquivo já liberado em `infra/releases/` |
| REL002 | block | não | digest novo em overlay de produção, ou imagem nova no render dela (ADR 0029), fora de uma candidata aceita (ou do registro de um PR urgente de hotfix válido, ADR 0020) |
| REL003 | warn | — | a candidata (ou o PR de produção) leva um target cuja versão já foi liberada em outro commit, com **outro conteúdo**: a tag `<alvo>/vX.Y.Z` (ou `vX.Y.Z` na raiz) já existe. Na liberação, o target recebe a próxima versão livre (pelo menos PATCH acima da maior liberada), com tag e Release próprios. Imagem reconstruída do **mesmo conteúdo** não gera aviso: vai sem tag nem Release novos e o PR diz isso numa linha. Também sem aviso e sem tag nem Release: a **mesma imagem** (digest) do Release da última versão liberada do target, como o revert que volta ao conteúdo anterior e reaproveita a imagem do cache (o PR diz isso numa linha; a versão nova não é criada). Nunca bloqueia (ADR 0033) |
| PRD001 | block | não | PR que muda produção (arquivo do overlay ou o **render** dele, por base, patch ou componente, ADR 0029) sem APPROVED de aprovador permitido no commit head. Não contam o autor, quem pediu a promoção ou o rollback, quem empurrou commit no PR nem quem escreveu o código entregue (`governanca.quatro_olhos`, ADR 0030); a mensagem diz quem não contou e por quê. Comentário depois da aprovação não a anula; pedido de mudança e revisão descartada anulam. `aprovadores: []` herda `aprovadores_padrao` da org |
| ENV001 | block | não | o PR altera overlay (`infra/kubernetes/kustomize/<alvo>/overlays/<env>/`), candidata ou aceite, ou o render (ADR 0029), de um ambiente em `ciclo.entrega.pausar` da branch base. Descongele num PR próprio antes. O PR de rollback do Hermes (título `hermes: rollback`, branch `hermes/rollback-`) passa se só devolve overlays a digests que o ambiente já usou |
| HOT001 | block | não | PR de branch `hotfix/` com o hotfix desligado na base (falta `ciclo.hotfix` ou `hotfix_pr` em `ciclo.canais`, ou `hermes.yml` da base inválido) |
| HOT002 | block | não | autor do PR `hotfix/` fora de `ciclo.hotfix.declarantes` (login ou time `<org>*<time>`) |
| HOT003 | block | não | com `exigir_incidente`, título do PR `hotfix/` sem a chave do incidente (`[INC-123]`) |
| HOT004 | block | não | título do PR `hotfix/` que não é `fix` ou tem `!`: hotfix só corrige (PATCH) |
| HOT005 | block/warn | não | pós-mortem vencido (`posmortem_url` vazio depois de `posmortem_ate`) em `.hermes/hotfix/` da base. Bloqueia PR `hotfix/` novo; nos outros PRs e no push é aviso |
| HOT006 | block | não | PR urgente do Hermes (`hermes: hotfix`, branch `hermes/hotfix-`) sem APPROVED de `ciclo.hotfix.aprovadores`; não contam o autor, o declarante nem quem participou da entrega (ADR 0030). Em modo dev vale a etiqueta `hermes:aprovado`. Substitui o PRD001 nesse PR |
| HOT007 | block | não | PR comum que cria, apaga ou altera `.hermes/hotfix/<N>.yml` além de preencher `posmortem_url` vazio com `https://...` |
| HOT008 | block | não | PR urgente diferente do que o Hermes abriria: registro novo inválido, arquivo além do registro e, por target, do `kustomization.yaml` e do `hermes-origem.yaml`, overlay que muda mais que a imagem do registro ou PR de origem que não é um `hotfix/` mergeado pelo declarante. Só sem HOT008 os digests do registro dispensam a candidata no REL002 |
| HOT009 | warn | — | `ciclo.hotfix` escrito, mas sem efeito: falta `hotfix_pr` em `ciclo.canais` ou um ambiente de produção |
| LIN001 | block | não | PR ou push em `release/` com as linhas ligadas e nome fora de `release/<alvo>/X.Y` (ou `release/X.Y` na raiz), target inexistente ou hotfix desligado na main (ADR 0026) |
| LIN002 | block | não | linha que não nasceu do commit de uma tag da série, série que avançou fora dela, commit de merge ou commit que não entrou por PR para a linha |
| LIN003 | block | não | mudança na linha (ou o commit da main que ela traz) que não é PATCH |
| LIN004 | block | não | falta `(cherry picked from commit <sha>)` no corpo do PR, ou o commit não está na main, já está na linha ou é um merge |
| LIN005 | block | não | arquivo fora do target da linha (e das dependências internas) ou que o commit da main não mudou |
| LIN006 | block | não | `hermes.yml`, `.github/`, `.hermes/waivers.yml` ou CODEOWNERS da linha diferentes dos da main, ou outra versão do engine |
| LIN007 | block | não | linha com menos proteção que a main (rulesets ativos). Rode `hermes setup org --apply` |
| LIN008 | block/warn | não | a entrega da linha rebaixaria ou trocaria a produção (bloqueia a entrega; no PR para a linha é aviso); ou PR de produção da main sem a correção que a linha já levou, ou com versão da série da linha |
| LIN009 | warn | — | `ciclo.linhas_de_manutencao: true` sem hotfix ligado ou sem `release/**` no caller |
| LIN010 | warn | — | cherry-pick adaptado: o diff do PR difere do commit da main |
| QUA001 | block | não | o PR leva a um ambiente um digest que um rollback tirou dele ou do ambiente anterior (candidata também). Promova um build corrigido ou libere o digest (ADR 0028) |
| QUA002 | block | não | liberação em `.hermes/quarentena/` inválida, que não corresponde a uma rejeição em vigor, junto com outra mudança, ou mudando/apagando uma que já existe |
| QUA003 | block | não | liberação de quarentena sem APPROVED de um aprovador de produção (sem lista, qualquer revisor) exceto quem abriu o PR ou empurrou commit nele (ADR 0030) |
| INF001 | block/warn | não | a infraestrutura falhou (Dagger, registry, API do GitHub, download de banco ou regras do scanner) e algo não pôde ser avaliado: código de saída 4, gate `error`. Reexecute o job. Em gate que não bloqueia no nível/modo, é aviso |
| TST001 | block/warn | sim | build ou testes de um target falharam |
| BLD001 | block/warn | não | o build da imagem de um target falhou: em PR, fila de merge ou dispatch, sem publicar; na main, ao publicar (aí sempre bloqueia). Registry ou rede fora do ar é INF001. A mensagem traz o fim do erro e o comando para reproduzir na raiz do repo: `docker build -f <alvo>/Dockerfile .` (ADR 0021) |
| CAC001 | info | — | havia imagem publicada para o mesmo conteúdo, mas sem prova de que a main a construiu: foi reconstruída. Esperado uma vez por target ao atualizar o engine (ADR 0029) |
| SEC001 | block | não | gitleaks encontrou segredo, inclusive em pasta de build versionada (`bin/`, `dist/`, `obj/`, `target/`...). `.gitleaks.toml`, `.gitleaksignore` e `gitleaks:allow` do repositório não dispensam |
| SAS001 | block/warn | sim | Semgrep encontrou achado. `.semgrepignore` e `nosemgrep` do repositório não dispensam: use waiver |
| ENG001 | info | — | gates do nível ainda não executados por esta versão do engine |
| DEV001 | warn | — | modo desenvolvimento ativo: o autor pode aprovar a própria promoção via etiqueta `hermes:aprovado` |
| DEV002 | warn | — | modo desenvolvimento expirado: ignorado |
| DEV003 | warn | — | modo desenvolvimento com validade acima de 90 dias: ignorado |
| DEV004 | warn | — | `modo_dev` no `hermes.yml`, mas a org não permite (`governanca.modo_dev_no_repo`): ignorado |
| DEV005 | warn | — | o modo dev deste repositório já usou o total acumulado (`governanca.modo_dev_total_dias`, padrão 180): ignorado. Renovar não reinicia; só a org estende (ADR 0030) |
| VUL001 | block/warn | sim | Trivy: dependência com CVE HIGH/CRITICAL corrigível. `.trivyignore` e `trivy.yaml` do repositório não dispensam. Com CRITICAL no relatório, não é dispensável |
| SCA001 | block/warn | sim | Trivy: licença proibida/restrita em dependência |
| SBM001 | block/warn | sim | Syft não gerou o SBOM |
| SIG001 | block/warn | não | cosign não assinou a imagem publicada (sem `id-token: write` ou sem identidade de assinatura conhecida, por exemplo); ou imagem reaproveitada sem a assinatura da main com o hash de conteúdo, que nunca é assinada de novo (ADR 0029); bloqueante: a imagem não é promovida |
| SIG002 | block/warn | não | PR de overlay (ou que põe uma imagem no render da produção, ADR 0029) com digest sem assinatura do workflow do engine, numa tag de versão, em push da branch padrão deste repo (ou da linha registrada para o digest, ADR 0027) |
| DPL001 | block | não | com `implantacao.confirmar` (ADR 0031): a promoção (ou o rollback) não foi confirmada no ambiente. O CD postou `failure`/`error` no GitHub Deployment do commit (ou de um descendente na `main`), ou nenhum `success` chegou em `prazo_minutos` contados do merge, ou o job não lê os Deployments (`deployments: read`). Nada segue: sem smoke, próximo passo, tag nem Release; sem rollback automático. A execução falha e o push seguinte reavalia. O aviso no PR da promoção cita os PRs de código que ela levou (reverta a causa, não o commit da promoção), e o **Caminho até produção** do PR de código mostra o ambiente com ❌ (o CD informou falha) ou ⚠️ (sem confirmação) e o próximo passo bloqueado |
| APR001 | warn | — | aprovação pendente com aprovador por time, e o CI sem token que leia membros de time: configure a App Hermes Leitura ou liste os usuários (ADR 0027) |

## Como um waiver dispensa um achado

O waiver ativo (`.hermes/waivers.yml` da branch base, validado por WAI001–WAI004) tem `regra`
igual ao nome de um gate executado (`test`, `sast`, `vulnerability`, `sca`, `sbom`) e `alvo` igual ao caminho de um target, ou nenhum `alvo` para valer no
repositório inteiro. O achado desse gate nesse target continua no relatório, como `info` e com
"dispensado por waiver de <dono> até <data>", e o resultado do gate fica `waived`. Achados não
dispensáveis (coluna acima, incluindo os de `signature` e `build`) e vulnerabilidades CRITICAL
(pelo relatório estruturado do Trivy, não pelo texto) nunca são dispensados.

As garantias trunk-based têm waiver por nome de regra, só para o repositório inteiro (sem
`alvo`): `branch-longa` (TBD001), `pr-grande` (TBD002) e `main-vermelha` (TBD003). Severidade
`warn` (padrão) ou `block` vem de `trunk.modo` e `trunk.main_vermelha` (ADR 0035).

As regras de banco também (ADR 0037): `changeset-alterado` (DB001), `sem-rollback` (DB002),
`destrutivo` (DB003) e `fora-da-pasta` (DB004), só sem `alvo`. Severidade `warn` (padrão),
`block` ou `desligado` vem de `banco.regras` (org, depois o `hermes.yml` da base); afrouxar num PR
é GOV010. Rodam no job `politica`, só no `pull_request` para a branch padrão, comparando
`infra/database/liquibase/` entre o ancestral comum e o head. Aceitam changelog XML, YAML, JSON e
SQL formatado (`--liquibase formatted sql`, `--changeset autor:id labels:pos`).

As regras de PR (CMT001, TBD001 a TBD003 e DB001 a DB005 (só no `pull_request`), ENV001, ACE001, PRD001, REL001, REL002, REL003, GOV010, HOT001 a HOT008, LIN001 a LIN008 e QUA001 a QUA003) rodam no evento `pull_request` e, desde a v0.24.0, também na fila de merge (`merge_group`), contra a `main` atual (ADR 0018).
