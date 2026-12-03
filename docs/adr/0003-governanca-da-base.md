# 0003 — Governança lida da branch base

**Contexto.** Se o CI lê a config do head do PR, o próprio PR pode afrouxar o gate que o
avalia: baixar o nível, desligar um check ou adicionar um waiver para si mesmo.

**Decisão.** Em PRs, `hermes.yml`, `waivers.yml` e a política vêm do commit **base**. O head só
é comparado contra eles: afrouxamento, auto-waiver e alvo removido com arquivos ainda
presentes geram achados de política.

**Consequências.** Mudar a governança exige um PR próprio, mergeado antes. Waivers entram
sozinhos, revisados.

**Atualização: scanners com configuração do engine.** O código escaneado não configura quem o
escaneia. gitleaks, Semgrep e Trivy rodam com a configuração fixa do engine: arquivos que eles
procuram no repositório (`.gitleaks.toml`, `.gitleaksignore`, `.semgrepignore`, `.trivyignore`,
`trivy.yaml`) e comentários (`gitleaks:allow`, `nosemgrep`) não dispensam achado. Exceção só por
waiver, da base, com dono e validade.
- O resultado vem do relatório JSON da ferramenta, não do código de saída nem do log resumido.
  Relatório ausente ou ilegível é falha de infraestrutura (INF001), nunca aprovação.
- O scan de segredos lê também as pastas de build que estiverem versionadas. As listas de
  exceções embutidas nas próprias ferramentas (por exemplo `node_modules` e arquivos de lock no
  gitleaks, pastas de teste no Semgrep) continuam valendo.
- Falso positivo que hoje depende de um desses arquivos passa a reprovar ao atualizar o engine:
  registre o waiver antes (`sast`, `vulnerability`, `sca`). Segredo não tem waiver no padrão da
  org: troque o valor de exemplo por um que não pareça credencial.
