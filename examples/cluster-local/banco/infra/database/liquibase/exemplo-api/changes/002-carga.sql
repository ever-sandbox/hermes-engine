--liquibase formatted sql

-- Label "pos": roda no Job PostSync, depois que a aplicação nova está saudável.
--changeset exemplo-api:3 labels:pos
INSERT INTO cliente (id, nome, email) VALUES (1, 'Cliente de exemplo', 'cliente@example.com');
--rollback DELETE FROM cliente WHERE id = 1;
