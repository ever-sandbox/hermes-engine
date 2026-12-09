# 0027 — GitHub Apps no lugar do PAT, com PAT de reserva

**Contexto.** A automação usava um token pessoal (PAT) guardado como secret da org: amplo, longo
e com o nome de uma pessoa. A assinatura (ADR 0011) conferia o workflow e o repositório, mas não
a branch nem o evento, e o job que roda código do PR também tinha o OIDC.

**Decisão.**

1. **Três Apps**, cada uma com a chave onde só quem precisa alcança:

   | App | Instalada em | Chave | Usada por |
   |---|---|---|---|
   | Hermes Entrega | só repos de produto (nunca engine, nunca `.github`) | environment `hermes-entrega` do repo, só a branch padrão (e `release/*`, `release/*/*` com as linhas ligadas), sem revisores | `hermes promote`, `hermes rollback` |
   | Hermes Governança | repos governados, engine e `.github` | environment `hermes-governanca` do `.github`, só a branch padrão | `hermes setup org` |
   | Hermes Leitura (opcional; obrigatória com `.github` privado) | só `.github` | secret da org (só lê) | membros de time (plano) e `hermes-org.yml` (todos os jobs) |

   O token é emitido no job pela action oficial fixada por SHA, vale no máximo uma hora e é
   revogado no fim. O da Entrega só alcança o próprio repositório e três permissões.
2. **Jobs separados no `ci.yml`.** `plan` roda o código do PR, sem environment, OIDC nem token de
   automação. `comentario` tem `pull-requests: write` do `GITHUB_TOKEN`. `assinar` é o único com
   `id-token: write` e não constrói nada: assina os digests do relatório. `entrega` é o único que
   declara o environment. `assinar` e `entrega` só rodam em push da branch padrão ou de linha
   ligada.
3. **Relatório entre jobs.** O artefato não vale por existir. Quem o produz publica o SHA-256 como
   saída do job; quem usa confere SHA-256, repositório, commit, evento e execução.
4. **Veredito.** O `hermes status` decide, pelo evento, se a entrega era devida. Devida: precisa de
   `success`. Não devida: precisa estar **pulada**. Job ausente reprova.
5. **Código do engine pelo commit do workflow.** Os jobs instalam o engine de
   `job.workflow_repository` em `job.workflow_sha`. O `engine-ref` só identifica a versão e tem de
   seguir `hermes/vX.Y.Z[-rc.N]` e ser igual à tag do `uses:`. Nenhuma expressão entra num `run:`
   (guard `workflows`).
6. **Verificação da assinatura.** Identidade ancorada em `hermes/vX.Y.Z[-rc.N]$`, `push` e a branch
   padrão. Digest que um registro de hotfix diz ter vindo de uma linha também aceita essa linha:
   registro da base (já conferido pelo HOT008) ou, com as linhas ligadas, o do próprio PR.
7. **PAT de reserva.** A App é preferida. O PAT (`HERMES_PAT`) entra só se a App não estiver
   configurada ou se a emissão falhar, sempre com um aviso `⚠` que diz qual dos dois, no log e no
   relatório.
   - `governanca.permitir_pat` (padrão `true`) no `hermes-org.yml`: com `false`, o engine recusa
     qualquer token que não seja de instalação de App. O tipo vem do prefixo do próprio token
     (`ghs_`; o tamanho não importa). Só a org decide, pelo arquivo publicado no `.github`; se ele
     não puder ser lido no Actions, a execução para (salvo `HERMES_SEM_ORG`, ADR 0005: sem org não
     há política).
   - O `GITHUB_TOKEN` do Actions nunca serve: PR aberto com ele não dispara o CI.
8. **Environment só quando pronto.** Um job que cita um environment que não existe faz o GitHub
   criá-lo sem proteção. Por isso o nome vem de uma variable do repo (`HERMES_ENTREGA_AMBIENTE`)
   que o `setup org` só cria com environment protegido, chave e client ID no lugar.
9. **Disparo manual** (`hermes-promover`, `hermes-rollback`) só vale a partir da branch padrão: o
   engine recusa outra ref antes de ler a config, e o environment não a aceita.
10. **Proteções do `setup org`.** Ruleset de tag `hermes/v*` no engine (criar pode; mover e apagar,
   não) e ruleset de PR no `.github`. Com a branch do `.github` protegida, o `setup org` abre PR em
   vez de gravar. Não exige nem sugere PAT.

**Atualização (v0.46.0).** Numa org que já tem um `.github` com conteúdo, o `setup org` não
destrói nada: sempre propõe por PR (nunca grava direto nem força a branch), não toca arquivo que
não gerou, o ruleset `hermes-org` vira opcional (`governanca.ruleset_org`), revisores e espera dos
environments das Apps ficam (com aviso) e só sai política de deploy que o Hermes cria.

**Imagens já assinadas.** O certificado traz a branch e o evento desde a primeira assinatura. As
imagens do ciclo normal foram assinadas em `push` na branch padrão, por uma tag de versão, e
continuam valendo. Uma imagem com várias assinaturas precisa de uma que sirva. Se a branch padrão
for renomeada, promova a partir de um build novo.

**Consequências e limites.**
- `permitir_pat: false` impede o Hermes de **usar** o PAT. Enquanto o secret existir, um workflow
  de quem tem escrita num repo ainda o alcança. A proteção completa é a opção desligada, o secret
  apagado e o PAT revogado.
- O caller precisa de `pull-requests: write` (o GitHub recusa iniciar sem ela; o `hermes doctor`
  acusa) e repassa `HERMES_ENTREGA_CHAVE` pelo nome: o valor do environment vence.
- O caller usa a tag (`@hermes/vX.Y.Z`), não o SHA: a identidade da assinatura contém a tag.
- `job.workflow_*` existe no github.com, não no GitHub Enterprise Server.
- Environments e rulesets em repositórios **privados** dependem do plano do GitHub. Sem eles, o
  repo segue com o PAT de reserva.
- Com as linhas ligadas, a chave também vale em `release/*`: criar essas branches passa a exigir a
  mesma confiança que a `main`.
- Aprovador por time precisa da App Leitura. Sem ela, o membro não é reconhecido e o relatório
  mostra APR001.
- Cada entrega com environment aparece como um *deployment* `hermes-entrega` no repo.
- O PR da automação passa a ter a App como autora. O HOT008 continua conferindo o conteúdo.
- As dependências do engine ainda são resolvidas na instalação; travá-las fica para outra decisão.

**Atualização ([ADR 0028](0028-entrega-reconciliada.md)).** O job `entrega` ganhou `statuses: read` (o
caller já concede `statuses: write`) para ver a execução anterior que não terminou.

**Atualização ([ADR 0031](0031-implantacao-confirmada.md)).** O job `entrega` ganhou `deployments: read`
para ler a confirmação do CD, com o `GITHUB_TOKEN`: a App Entrega não muda. O caller precisa conceder
`deployments: read`.

**Atualização: `.github` privado.** Todos os jobs leem o `hermes-org.yml` com a App Leitura. No job que
roda código do PR, a leitura é um passo próprio (`hermes leitura`), antes do checkout: ele grava o
resultado num arquivo da execução e revoga o token. O `hermes ci` não recebe token nem chave. A versão do
uv é explícita nos workflows: sem isso, quem escolhia era um arquivo do repositório avaliado.
- Alternativas descartadas: um job só de leitura (a saída apareceria no log e nos artefatos, e uma
  reexecução parcial usaria uma política velha) e o token no `hermes ci` apagado do ambiente (continua
  legível no processo).
- O que isola: processo, passo e contêiner. O job ainda é a mesma máquina.
