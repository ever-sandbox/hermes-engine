# Imagem de migração do target exemplo-api: hermes-liquibase + a pasta do target, no mesmo
# caminho do repositório. No Hermes de verdade, o job de build gera esta imagem (ADR 0037);
# aqui o banco.sh constrói na sua máquina.
ARG BASE
FROM ${BASE}
ARG VERSAO
ENV HERMES_BANCO_CHANGELOG=infra/database/liquibase/exemplo-api/changelog-master.xml \
    HERMES_VERSAO=${VERSAO}
COPY infra/database/liquibase/exemplo-api/ /workspace/infra/database/liquibase/exemplo-api/
