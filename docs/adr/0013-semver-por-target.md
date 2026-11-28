# 0013 — SemVer por target a partir dos commits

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
  1. o rodapé `Versao: <alvo>=<major|minor|patch|nenhuma>`;
  2. o escopo que nomeia o target (`feat(pix-api,receipt-kit): ...`);
  3. sem escopo, ou com escopo que não é target, o tipo vale para todos;
  4. um target tocado mas fora dos escopos recebe `patch` quando o commit é versionável.

  O squash com `COMMIT_MESSAGES` conta cada `* tipo(escopo): ...` do corpo como um commit.
- **Onde aparece:**
  - `versions` no `hermes-report.json` e "Versões" no resumo. No PR é a versão prevista, que
    nunca reprova.
  - No push da main, cada imagem publicada ganha a tag `X.Y.Z-build.<run>.<sha7>` no mesmo
    digest (OCI não aceita o `+` do SemVer) e `version` no artefato.
- **Liberação (próxima entrega).** A candidata congela a versão de cada target e grava
  `vX.Y.Z-rc.N`. O merge em produção grava:
  - `vX.Y.Z` no registry;
  - a tag Git `<alvo>/vX.Y.Z` no commit de origem;
  - um GitHub Release com as notas.

  O CHANGELOG vive nas notas do Release, não em arquivo no target. Commitar um CHANGELOG no
  target mudaria o hash e reconstruiria a imagem.

**Consequências.**
- Para a versão ficar certa, o checkout precisa de `fetch-depth: 0`, que já é exigido.
- Sem tags no repositório, todo target começa em 0.1.0.
- Ainda não tratado: a linha de manutenção `release/X.Y` (só patch).
