# 0014 — Imagem reaproveitada pelo hash de conteúdo

**Contexto.** Trocar a versão do engine ou mexer no `hermes.yml` seleciona todos os targets
(caminho fora de target conta para todos). Cada build publicava uma imagem nova, mesmo sem
mudança de código. O digest mudava e a promoção levava esse rebuild até prod com a mesma
versão, que não podia ser etiquetada porque `<alvo>/vX.Y.Z` já existia.

**Decisão.**
- **Hash de conteúdo.** O plano calcula o hash de conteúdo de cada target: o sha256 dos
  pares (caminho, blob do git) do target e das suas dependências internas. Para o target na
  raiz, ficam de fora `infra/`, `.github/`, `.hermes/`, `hermes.yml` e a documentação
  (`docs/`, `mkdocs.yml`, `catalog-info.yaml`), que não entram na imagem. O hash vai em
  `plan.targets[].content_hash`.
- **Reaproveitamento.** No push da main, se o registry já tem `<imagem>:hash-<40>`, o Hermes usa
  esse digest sem build. Senão, constrói e publica com essa etiqueta. A imagem também recebe
  `sha-<commit>` e `X.Y.Z-build.N.sha7`. O resultado aparece em `plan.targets[].cache`
  (`reused` ou `executed`).
- **Promoção.** O PR de dev leva só os digests que diferem dos de dev. Sem nenhum diferente,
  não abre PR.

**Consequências.**
- Mudança só de configuração não reconstrói nem promove nada.
- O build depende do Dockerfile do target e do que ele copia. Dockerfile que copia algo fora do
  target e das dependências fica fora do hash. O padrão de monorepo não faz isso.
- Testes e scans continuam rodando para os targets selecionados. Só a imagem vem do cache.
