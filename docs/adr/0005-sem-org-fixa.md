# 0005 — Nenhum nome de org no código

**Contexto.** Org, registry e runner escritos direto no código amarram a plataforma a um lugar
e, num repo público, vazam informação interna.

**Decisão.** Tudo que é específico de org mora no `hermes-org.yml` (repo `.github`). Os
exemplos usam a org fictícia `acme`. O guard `literals` reprova termos proibidos, que vêm de
um secret ou de um arquivo local não versionado, nunca do repo.

**Consequências.** Levar o Hermes para outra org = `hermes setup org` + `hermes init`, sem
editar código.
