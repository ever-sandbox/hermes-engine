# 0011 — Assinatura keyless das imagens e verificação na promoção

**Contexto.** A promoção copia digests entre overlays. Sem assinatura, qualquer digest colado num
PR (de uma imagem construída fora do Hermes) poderia chegar a um ambiente.

**Decisão.**
- **Assinar.** Em push confiável, depois de publicar cada imagem, o workflow reutilizável do
  engine roda `cosign sign` keyless com o OIDC do GitHub Actions (`id-token: write`). Não há
  chave para guardar ou rotacionar. A anotação `hermes.repo=<owner>/<repo>` registra quem
  construiu.
- **Verificar.** Todo PR que muda um overlay (`infra/kubernetes/kustomize/<target>/overlays/`)
  tem cada digest verificado com `cosign verify`, exigindo:
  - certificado do workflow `<engine>/.github/workflows/ci.yml` numa tag `hermes/v*`;
  - emissor `https://token.actions.githubusercontent.com`;
  - repositório do workflow e anotação iguais ao repo do PR.
- **Gate `signature`.** Bloqueia em silver e gold, conforme a matriz de níveis.
  - **SIG001:** a assinatura falhou no build. Com o gate bloqueante, a imagem não vira artefato
    e não é promovida.
  - **SIG002:** a verificação falhou na promoção. Com o gate bloqueante, o PR é reprovado.
- O engine repo vem do `engine.repo` do `hermes-org.yml`.

**Consequências.**
- O caller precisa de `permissions: id-token: write`; o `hermes doctor` acusa a falta.
- Digests anteriores à assinatura não passam mais na promoção em silver e gold: promova a
  partir de um build novo.
- As assinaturas vão para o log público de transparência do Sigstore (Rekor) com o nome da
  imagem. Em repositórios privados corporativos, avalie um Sigstore privado antes de ligar.
- Próximo passo: Kyverno `verifyImages` no cluster com a mesma identidade.

**Atualização.** A assinatura leva também o target e o hash de conteúdo, e imagem reaproveitada nunca
é assinada de novo ([ADR 0029](0029-cache-e-producao-conferidos.md)).
