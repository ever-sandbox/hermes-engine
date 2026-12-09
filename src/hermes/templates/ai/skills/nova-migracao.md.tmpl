---
name: nova-migracao
description: Cria um changeSet Liquibase seguro (id, autor, rollback, expandir e contrair) na pasta de migrações de um target, no padrão do Hermes (ADR 0037, regras DB001 a DB005). Use ao criar ou alterar tabelas, colunas, índices ou dados de referência.
---
# Nova migração

**Entradas:** ID do target e a mudança de schema.

**Onde:** `infra/database/liquibase/<ID>/`. O mestre é `changelog-master.xml`; changeSets novos
entram no fim dele ou em `changes/NNNN-descricao.xml` incluídos pelo mestre (sempre dentro da pasta
do target: DB004).

**Passos**

1. Primeira migração do target? Crie a pasta com o `changelog-master.xml` (copie o cabeçalho de
   outro target) e, nos overlays `dev` e `homolog` do target, o `banco.yaml` e o componente
   `../../../../components/liquibase` (veja um target que já tem banco). Em `prod`, inclua o
   componente só depois que a primeira promoção trouxer o digest da imagem de migração.
2. Escreva o changeSet com `id="NNNN-descricao"` (próximo número), `author` (o time) e um
   `<rollback>` quando o Liquibase não sabe desfazer sozinho (`sql`, `update`, `delete`,
   `dropTable`...: DB002).
3. **Expandir e contrair:** a migração roda antes da versão nova da aplicação, com a antiga ainda
   no ar. Só acrescente (tabela nova, coluna que aceita nulo, índice). Apagar ou renomear o que a
   versão antiga usa fica para a versão seguinte, num changeSet com `labels="pos"` (DB003).
4. Nunca altere um changeSet que já está na `main` (DB001): a correção é um changeSet novo.
5. Teste local: `make local-up` e `make db-migrate`; rode de novo e veja que nada é reaplicado.
6. O PR mostra o resultado das regras DB001 a DB005; o time de banco revisa (CODEOWNERS de
   `/infra/database/`).

**Título do PR:** `feat(<ID>): <o que a migração faz>`.

**Não faça:** credencial, URL de banco ou dado real em changeSet, seed ou exemplo.
