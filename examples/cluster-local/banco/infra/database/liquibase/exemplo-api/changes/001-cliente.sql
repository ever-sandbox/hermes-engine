--liquibase formatted sql

-- Expandir: tabela nova. A versão anterior da aplicação não a usa, então pode rodar antes dela.
--changeset exemplo-api:1
CREATE TABLE cliente (
  id   BIGINT PRIMARY KEY,
  nome VARCHAR(100) NOT NULL
);
--rollback DROP TABLE cliente;

--changeset exemplo-api:2
ALTER TABLE cliente ADD COLUMN email VARCHAR(200);
--rollback ALTER TABLE cliente DROP COLUMN email;
