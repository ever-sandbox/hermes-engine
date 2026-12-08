# 0033 — Versão é conteúdo, imagem é digest

**Contexto.** Até a v0.38, uma mesma entrega tinha até seis nomes no registry e dois no git:
`X.Y.Z-build.<run>.<sha7>`, `sha-<sha12>`, `hash-<40>`, `rc.<N>`, `vX.Y.Z-rc.<N>`, `vX.Y.Z` e
`vX.Y.Z_build.<N>` na imagem; `<alvo>/vX.Y.Z` e `<alvo>/vX.Y.Z+build.<N>` no git (ADR 0013,
desde a v0.37.0). A reconstrução escrevia a mesma coisa de dois jeitos (`+` no git, `_` no
registry, porque OCI não aceita `+`). E a mesma versão podia ter dois conteúdos: um `chore:` no
Dockerfile mudava a imagem sem subir a versão, e dois `fix:` seguidos na main antes da
liberação calculavam a mesma próxima versão.

**Decisão.**

1. **Versão identifica conteúdo.** Mudou arquivo do target (o mesmo recorte do hash de
   conteúdo, sem a documentação), a versão sobe **pelo menos PATCH**, seja qual for o tipo do
   commit. `feat:` continua subindo MINOR e `!`/`BREAKING CHANGE` MAJOR. O rodapé
   `Versao: <alvo>=nenhuma` não segura mais a versão de um target cujo arquivo mudou.
2. **Imagem é o digest.** A liberação depois de produção compara o conteúdo do target no commit
   da tag existente e no commit da imagem:
   - **mesmo conteúdo** (imagem reconstruída: imagem base nova, cache perdido): nenhuma tag,
     etiqueta ou Release novos. A versão continua a mesma, e o digest novo fica na origem do
     ambiente (`hermes-origem.yaml`);
   - **conteúdo diferente**: a liberação recebe a **próxima versão livre** (o nível dos commits
     desde a maior versão liberada, nunca menos que PATCH), com tag, etiqueta e Release próprios.
     As notas dizem qual versão já era de outro conteúdo;
   - **sem como comparar** (commit da tag fora do clone): vai sem tag nem Release, com aviso.
3. **O que humanos veem no registry:** `vX.Y.Z-rc.<N>` (candidata) e `vX.Y.Z` (liberada). As
   etiquetas internas são `sha-<sha12>` (rastreio do commit) e `hash-<40>` (cache, ADR 0029).
   Saem `X.Y.Z-build.<run>.<sha7>`, `rc.<N>` sozinho (fica só para target sem versão),
   `vX.Y.Z_build.<N>` e a tag git `+build.<N>`.
4. **REL003** passa a avisar só quando o conteúdo é diferente (a versão final muda na
   liberação). Mesmo conteúdo é uma linha informativa no corpo do PR, sem aviso.

**Consequências.**

- Cada versão liberada corresponde a um conteúdo só, e cada conteúdo a uma versão só.
- A versão mostrada antes de produção (na candidata, `vX.Y.Z-rc.<N>`) pode subir na liberação
  quando outro conteúdo levou aquela versão antes. O REL003 avisa isso antes do merge.
- Tags `+build.<N>` e etiquetas `_build.<N>` e `X.Y.Z-build...` já criadas continuam no git e no
  registry; o Hermes não as cria mais e nunca as usou como base de versão.
- Substitui a parte de reconstrução (`+build.<N>`) e a etiqueta `X.Y.Z-build...` do ADR 0013.
