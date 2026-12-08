# 0013 — SemVer por target a partir dos commits

> **Atualizado pelo ADR 0033 (v0.39.0):** a reconstrução `+build.<N>` e a etiqueta
> `X.Y.Z-build.<run>.<sha7>` saíram. Versão é conteúdo; imagem reconstruída fica com a versão.

**Contexto.** Até aqui só o digest identificava o que estava em cada ambiente. Times e
auditoria precisam de uma versão legível por target, sem escrevê-la à mão. O jenkins-mtenant
já tinha a regra (Conventional Commits por unidade do monorepo), validada com os times.

**Decisão.**
- **Base.** A versão parte da última tag estável do target: `<alvo>/vX.Y.Z` no monorepo, ou
  `vX.Y.Z` para o target na raiz do repositório. Pré-releases não contam.
- **Nível.** Entre os commits desde a base que tocam o caminho do target:
  - `feat` sobe MINOR, `fix` sobe PATCH, `!` ou `BREAKING CHANGE` sobe MAJOR;
  - os demais tipos não sobem;
  - sem tag anterior, parte de 0.0.0 e nunca fica abaixo de 0.1.0.
- **Commit que toca vários targets.** Cada target decide, nesta ordem:
  1. o rodapé `Versao: <alvo>=<major|minor|patch|nenhuma>` (`Versão:` também vale desde a v0.21.0);
  2. o escopo que nomeia o target (`feat(pix-api,receipt-kit): ...`);
  3. sem escopo, ou com escopo que não é target, o tipo vale para todos;
  4. um target tocado mas fora dos escopos recebe `patch` quando o commit é versionável.

  O squash com `COMMIT_MESSAGES` conta cada `* tipo(escopo): ...` do corpo como um commit.
- **Onde aparece:**
  - `versions` no `hermes-report.json` e "Versões" no resumo. No PR é a versão prevista, que
    nunca reprova. No PR e na fila de merge, a prévia usa o título do PR (que vira a mensagem
    do squash) no lugar dos commits da branch, somado aos commits da base desde a última tag.
    Trocar o título de `fix:` para `feat:` muda a prévia. No push nada muda.
  - No push da main, cada imagem publicada ganha a tag `X.Y.Z-build.<run>.<sha7>` no mesmo
    digest (OCI não aceita o `+` do SemVer) e `version` no artefato.
- **Liberação:**
  - O `hermes-origem.yaml` guarda a versão do build (`versao`). A candidata congela essa versão
    por alvo (`alvos.<alvo>.versao`) e grava `vX.Y.Z-rc.N` além de `rc.N`.
  - O merge do PR de produção da candidata N dispara, para cada alvo com versão:
    - a tag Git `<alvo>/vX.Y.Z` (ou `vX.Y.Z` na raiz) no commit do build;
    - `vX.Y.Z` na imagem, no mesmo digest;
    - um GitHub Release `<alvo> vX.Y.Z` com as notas, agrupadas em quebras, novidades e
      correções, desde a versão anterior.
  - Tag já existente em outro commit (imagem reconstruída só com `chore:`, `ci:`...) vira uma
    reconstrução, desde a v0.37.0: tag `<alvo>/vX.Y.Z+build.<N>` (metadado de build do SemVer;
    a original conta como 1, a primeira reconstrução é 2), etiqueta `vX.Y.Z_build.<N>` na
    imagem (OCI não aceita `+`) e Release `<alvo> vX.Y.Z+build.<N>` com as notas desde a
    reconstrução anterior. A tag original nunca muda, e tags `+build` não contam no cálculo da
    próxima versão. Passadas 50 reconstruções, o alvo vai sem tag nem Release, com um aviso
    (`⚠`) pedindo um PR `fix:` ou `feat:`. Reexecutar é seguro: a reconstrução já gravada
    para o mesmo commit é reaproveitada. Antes, o alvo ia para produção sem tag nem Release.
  - O mesmo caso é avisado antes, na candidata e no PR de produção (REL003, aviso): o corpo do
    PR diz que o target vai para produção como reconstrução `X.Y.Z+build.<N>`, e o `Hermes CI`
    do PR registra o achado. A regra é a mesma da liberação (tag existente apontando para outro commit), lida
    na API do GitHub; se a leitura falhar, o PR abre sem o aviso.
  - O CHANGELOG são as notas dos Releases, não um arquivo no target. Commitar um arquivo
    mudaria o hash e reconstruiria a imagem.

**Consequências.**
- Para a versão ficar certa, o checkout precisa de `fetch-depth: 0`, que já é exigido.
- Sem tags no repositório, todo target começa em 0.1.0.
- A linha de manutenção `release/X.Y` (só patch) está no [ADR 0026](0026-linha-de-manutencao.md).
- Desde a v0.21.0, o título do PR (que vira a mensagem do squash) precisa seguir Conventional
  Commits (CMT001, bloqueante e não dispensável), e o `hermes setup org` deixa só o squash
  ligado nos repositórios. Sem isso, um título fora do padrão gerava versão errada em silêncio.
  O caller escuta `pull_request: edited` para reavaliar quando o título muda.
