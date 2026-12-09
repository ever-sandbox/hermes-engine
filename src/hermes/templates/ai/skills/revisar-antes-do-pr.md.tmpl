---
name: revisar-antes-do-pr
description: Confere a mudança antes de abrir o PR, com os mesmos checks do Hermes CI (doctor, plan, testes, título, tamanho, segredos). Use sempre antes de abrir ou atualizar um PR neste repositório.
---
# Revisar antes do PR

**Passos**

1. `make doctor`: contratos, callers, targets e Kustomize. Nenhuma linha com erro.
2. `make plan`: os targets selecionados são os que você mudou (e os que dependem deles). Target
   inesperado = mudança fora do lugar.
3. Testes da stack de cada target mudado (`dotnet test`, `mvn -B verify`, `npm test`) ou
   `make test`, que roda o mesmo motor do CI em contêiner.
4. Tamanho: `git diff --shortstat origin/main...` até ~400 linhas (sem lockfiles). Maior que
   isso, quebre em PRs menores (TBD002). Branch com mais de 3 dias: rebase e entregue (TBD001).
5. Segredos: nada de token, senha, chave ou URL com credencial no diff
   (`git diff origin/main... | grep -iE "senha|password|secret|token|BEGIN .*KEY"`).
6. Título em Conventional Commits com o ID do target no escopo (CMT001):
   `feat(<ID>): ...`, `fix(<ID>): ...`.
7. Descrição do PR: objetivo, targets afetados, risco, testes feitos e, com banco, o plano de
   expandir e contrair. Diga se a IA produziu parte relevante da mudança.

**Não faça:** desligar teste, gate ou regra para o PR passar; editar `infra/releases/`,
`hermes-origem.yaml` ou o `images:` dos overlays.
