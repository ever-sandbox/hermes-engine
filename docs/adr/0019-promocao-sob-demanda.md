# 0019 — Promoção sob demanda pelo workflow_dispatch

**Contexto.** A cadeia de promoção só anda sozinha: o merge de uma promoção abre a seguinte
(ADR 0007, 0012). Quando ela para, ninguém tem como pedir o próximo passo sem mexer em
overlay à mão. Casos comuns:

- a promoção foi fechada sem merge e agora é preciso reabrir;
- o ambiente estava congelado e foi liberado;
- o portal quer um botão "promover para homolog".

**Decisão (v0.25.0).**

1. Novo modo do comando: `hermes promote --ambiente X [--target T] [--motivo M]`. Sem
   `--ambiente`, o `promote` continua sendo a cadeia automática do push.
2. O destino precisa existir e ter `promove_de` (senão, código 2). Ambiente em
   `ciclo.entrega.pausar` é recusado com código 3. Sem diferença de digest entre a origem e o
   destino, o comando avisa "nada a promover" e sai com 0.
3. O PR é **o mesmo** da cadeia, montado pelo mesmo código (`services/promotion_pr.py` e
   `services/candidate.py`):
   - destino comum: `hermes: promover <X> (<sha7>)`, com os digests do overlay de origem e o
     `hermes-origem.yaml` que acompanha cada digest;
   - destino com `producao: true`: a candidata `hermes: candidata <N> para <X>`, com a
     etiqueta `rc.<N>`.
4. O corpo do PR registra quem pediu (`GITHUB_ACTOR`) e o motivo.
5. Não há PR duplicado. Se já existe um PR aberto para o destino no mesmo commit, ele é
   atualizado no lugar. Se for de outro commit, o novo PR substitui o antigo, como na cadeia.
6. O workflow reutilizável é `.github/workflows/promote.yml` e o caller gerado pelo
   `hermes init` é `.github/workflows/hermes-promover.yml` (`workflow_dispatch` com
   `ambiente`, `target` e `motivo`). Os inputs chegam ao comando por variável de ambiente,
   nunca colados no `run:`, então um motivo com aspas ou `$(...)` não vira comando.

**Consequências.**
- O dispatch só **abre** o PR. `Hermes CI`, aprovações (PRD001, ACE001) e congelamento
  (ENV001) continuam no PR. Quem pode disparar o workflow não ganha poder de deploy.
- O portal dispara o workflow pela API com os mesmos inputs. Esse contrato (nome do arquivo e
  inputs) só muda com outro ADR.
- A promoção sob demanda leva só os targets cujo digest difere entre origem e destino. Os
  arquivos alterados no PR são os mesmos da cadeia.
- O `hermes doctor` avisa (sem bloquear) quando o caller `hermes-promover.yml` falta.

**Atualização ([ADR 0028](0028-entrega-reconciliada.md)).** O PR que substitui outro leva os targets dele,
mesmo com `--target`. Target em quarentena é recusado (código 3). Reexecutar um disparo antigo usa o
estado atual da main.
