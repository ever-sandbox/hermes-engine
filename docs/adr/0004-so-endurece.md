# 0004 — Política "só endurece" entre org e repo

**Contexto.** Um merge genérico de config permite que o repo desligue o que a org exige,
inclusive por omissão.

**Decisão.** Cada campo de política tem uma direção de rigor. O valor efetivo é o mais rígido
entre o piso da org e o pedido do repo. Omitir um campo herda o piso. Pedir menos gera o achado
`POL001`, que não pode ser dispensado.

**Consequências.** A org consegue garantir mínimos sem revisar cada repo. Cada campo novo
precisa declarar sua direção de rigor.

**Atualização.** O `ciclo` também: afrouxá-lo pede um aprovador da org
([ADR 0030](0030-quem-pode-aprovar.md)).
