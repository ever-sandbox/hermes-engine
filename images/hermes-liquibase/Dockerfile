# hermes-liquibase: Liquibase + driver JDBC do PostgreSQL + o wrapper hermes-banco (ADR 0037).
# A imagem de migração de cada target é "FROM hermes-liquibase" mais a pasta do target em
# /workspace/infra/database/liquibase/<target>/. Referência: docs/referencia/banco.md.
#
# Tudo fixo por digest ou checksum: trocar versão é mudar este arquivo num PR.
FROM docker.io/liquibase/liquibase:5.0.4@sha256:060f96efff4811ccf03957ff3160f21ea04139b89940640f8ad54a065cdc6906

# O Liquibase 5 não traz mais drivers JDBC: o do PostgreSQL entra aqui, baixado do Maven Central
# e conferido pelo sha256 (o build para se não bater). Oracle e SQL Server: veja "Outros bancos"
# na referência. RUN em vez de "ADD --checksum" para funcionar também no podman/buildah.
ARG PGJDBC_URL=https://repo1.maven.org/maven2/org/postgresql/postgresql/42.7.15/postgresql-42.7.15.jar
ARG PGJDBC_SHA256=9776fca62dfc84f312d5c1aff9791f6f3cf56d518a8eca4a3a8dca7a95ef8881
USER root
RUN curl -fsSL -o /liquibase/lib/postgresql.jar "$PGJDBC_URL" \
    && echo "$PGJDBC_SHA256  /liquibase/lib/postgresql.jar" | sha256sum -c - \
    && chmod 0644 /liquibase/lib/postgresql.jar

COPY --chmod=0755 hermes-banco.sh /usr/local/bin/hermes-banco

# Sem telemetria e sem banner; o caminho do repositório começa em /workspace.
ENV LIQUIBASE_ANALYTICS_ENABLED=false \
    LIQUIBASE_SHOW_BANNER=false \
    HERMES_BANCO_RAIZ=/workspace

WORKDIR /workspace

# Usuário numérico: o Kubernetes só confere runAsNonRoot com UID (o da imagem base é 1001).
USER 1001:1001

ENTRYPOINT ["/usr/local/bin/hermes-banco"]
