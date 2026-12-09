# 0031 — Implantação confirmada pelo GitHub Deployments

**Contexto.** O merge do PR de promoção só muda o git. Quem aplica no cluster é o CD (Argo CD,
Flux, um script), que lê o git no ritmo dele: o Argo CD, por exemplo, olha a cada minuto ou mais.
O `hermes promote` roda segundos depois do merge, e o Hermes não sabia se a promoção já estava no
ambiente. Três efeitos:

- com `alvos.smoke.<target>.urls`, o smoke chamava o ambiente real antes da sincronização. O health
  da versão **anterior** respondia 200 e o Hermes abria a próxima promoção ou a candidata com a
  versão nova sem testá-la;
- em produção, a tag, o Release e o aviso "release" saíam no merge, mesmo com a sincronização
  quebrada ou o pod em CrashLoop;
- nada no GitHub mostrava o que estava implantado em cada ambiente.

**Decisão.**

1. **Sinal: GitHub Deployments.** O CD avisa no próprio repositório: cria um Deployment com
   `ref` = o commit da `main` que aplicou e `environment` = o nome do ambiente do Hermes (`dev`)
   ou o ambiente e o target (`dev/loja-api`, para quem tem uma aplicação por target), e posta o
   estado (`success`, `failure`, `error`). O Argo CD Notifications faz isso com o serviço
   `github` (veja `examples/cluster-local`); Flux e scripts têm o equivalente.
2. **Espera antes de seguir.** Com `implantacao.confirmar: true`, o merge de uma promoção (ou de
   um rollback, ou de um hotfix em produção) espera, **antes** do smoke, do próximo passo e da
   Release:
   - um Deployment `success` do commit promovido **ou de um descendente dele na `main`**: o CD
     aplica a ponta, e o que entrou depois não tira o que este commit trouxe (o que um commit mais
     novo mudou já é dele, ADR 0028);
   - de cada target cujo manifesto o commit mudou, pelo ambiente inteiro ou pelo `ambiente/target`.
     Só o `hermes-origem.yaml` mudado não vai ao cluster e não espera nada;
   - deployment de commit mais antigo, ou fora da `main`, não conta.
3. **DPL001.** `failure`/`error` no deployment mais novo (sem nenhum `success`) ou prazo esgotado:
   a promoção **não foi implantada**. Não roda o smoke, não abre o próximo passo, não cria tag nem
   Release. O Hermes avisa no Teams (evento `falha`), comenta no PR do merge, escreve no relatório
   e na anotação do run, e a execução falha (`Hermes CI` vermelho no commit).
4. **Sem rollback automático.** Implantação não confirmada não prova que o app está ruim: pode ser
   o CD parado, a notificação mal configurada ou a API fora do ar. Voltar a versão por isso seria
   mexer num ambiente que talvez esteja certo. O Hermes bloqueia e avisa; o rollback continua
   sendo do smoke reprovado ou de uma pessoa.
5. **Retomada.** Como a execução falhou, o push seguinte refaz a etapa (ADR 0028). O prazo conta
   **do merge**: a retomada de um commit antigo consulta uma vez, sem esperar de novo.
6. **Configuração org → repo → ambiente.** `implantacao: {confirmar, prazo_minutos}` no
   `hermes-org.yml` (padrão da org), em `ciclo.implantacao` do `hermes.yml` e em cada ambiente; o
   mais específico vence, campo a campo. Padrão: `confirmar: false` (quem não tem CD avisando não
   muda nada) e 15 minutos. Teto de 30 minutos: o job de entrega tem 45 e ainda faz smoke e PRs.
   Desligar a confirmação num ambiente que a tinha afrouxa o ciclo (GOV010, ADR 0030).
7. **Espera econômica.** Uma consulta a cada 15 s, só aos ambientes e targets do commit, lendo os
   estados apenas dos deployments que contam. Sem acesso (401/403/404) falha na hora, com a
   correção; erro passageiro da API é repetido até o prazo.
8. **Permissão.** Só o job `entrega` ganhou `deployments: read`, e a leitura usa o `GITHUB_TOKEN`
   (como o status das execuções anteriores, ADR 0028). A App Hermes Entrega **não** ganha
   permissão nova. O caller gerado concede `deployments: read`; o `hermes doctor` acusa a falta.

**Por que Deployments, e não a API do Argo CD.**
- Sem credencial do cluster no GitHub Actions: o runner nunca alcança o CD; quem fala é o CD, que já
  tem acesso ao cluster.
- Neutro de ferramenta: Argo CD, Flux ou um script postam o mesmo sinal. O Hermes não conhece o CD.
- Auditável no GitHub: a aba *Deployments* e o histórico de cada ambiente mostram o que foi aplicado,
  quando e por quem, ao lado dos PRs de promoção.

**Consequências.**
- **Smoke por URL só é confiável com a confirmação ligada.** Sem ela, o smoke pode medir a versão
  anterior. Smoke em contêiner (sem `urls`) testa a imagem e não depende do cluster.
- **Quem cria deployments é confiável como o CD.** Quem tem escrita no repositório pode postar um
  `success` falso; o sinal é de observabilidade, não um controle de acesso. Os controles de produção
  continuam sendo a candidata, o aceite e a aprovação (PRD001, ACE001).
- **Ao atualizar o engine, atualize o caller** (`hermes init` ou acrescente `deployments: read` em
  `permissions`): sem ela, o GitHub recusa iniciar o workflow, mesmo com a confirmação desligada.
- O CD precisa configurar `required_contexts: []` (senão o GitHub recusa criar o deployment enquanto
  o `Hermes CI` do commit não termina) e não pedir merge automático (`auto_merge: false`).
- Uma aplicação por target com `environment` só do ambiente faz o primeiro target confirmado valer
  pelos outros: use `ambiente/target` nesse caso.
- O GitHub cria um *environment* para cada nome novo de deployment. O nome `hermes-entrega` é do
  job de entrega: não use como ambiente do Hermes.
- Com o Argo CD, a sincronização que não muda nada (o commit não tocou na aplicação) não gera
  notificação: por isso só os targets cujo manifesto mudou são esperados.

## Adendo (09/12/2026): o que o ciclo real mostrou

A confirmação foi validada num ciclo completo, com um DPL001 de verdade: a imagem passou no CI e
não subiu no cluster (`CreateContainerConfigError`). Nada seguiu, como previsto. Quatro ajustes
vieram dali (v0.46.3):

- **Caminho até produção.** O comentário lia só o git e mostrava `dev ✅` depois do DPL001, com o
  próximo passo "a promoção para homolog abre quando…". Agora a implantação não confirmada naquela
  execução aparece como `dev ❌` (o CD informou falha) ou `dev ⚠️` (sem confirmação no prazo), as
  etapas seguintes ficam `○` e o próximo passo diz que nada segue até a correção.
- **A dica aponta a causa.** O aviso do DPL001 e o TBD003 (a main fica vermelha no commit da
  promoção) mandavam `git revert <commit da promoção>`. Isso não conserta a main: a mudança de
  código continua lá, e o push seguinte a promove de novo. Agora citam os PRs de código que a
  promoção levou (os commits entre a origem anterior e a nova de cada target) e o botão *Revert*
  do GitHub, cujo título (`Revert "…"`) o CMT001 passou a aceitar.
- **Prazo com banco.** Com o Liquibase, o `PostSync` segura a sincronização até o rollout estourar
  o `progressDeadlineSeconds` (600 s no Kubernetes), e a falha chegou cerca de 11 min depois do
  merge, perto do prazo padrão de 15. Escolha: o `Deployment` gerado pelo `hermes init` e pelo
  `hermes novo` vem com `progressDeadlineSeconds: 300`, e o `prazo_minutos` padrão continua 15.
  Uma regra só, no manifesto, vale com e sem banco; subir o prazo padrão atrasaria todo aviso de
  prazo esgotado. Detalhes em [banco](../referencia/banco.md#prazo-da-confirmacao-da-implantacao-dpl001).
- **Release sem imagem nova.** O revert que voltou ao conteúdo anterior gerou uma versão nova com
  o mesmo digest da última liberação, com tag e Release. Agora a produção com a mesma imagem do
  Release da última versão do target vai sem tag nem Release, como a imagem reconstruída
  (ADR 0033; REL003 em [regras](../referencia/regras.md)).
