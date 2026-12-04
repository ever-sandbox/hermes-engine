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
  target, das dependências e das entradas compartilhadas abaixo fica fora do hash.
- Testes e scans continuam rodando para os targets selecionados. Só a imagem vem do cache.

**Atualização: entradas compartilhadas do build.** O hash de um target em subpasta também
inclui, além dele e das dependências internas:
- `global.json`, `Directory.Build.props`, `Directory.Build.targets`, `Directory.Packages.props`,
  `nuget.config` (em qualquer caixa) e `package-lock.json` na raiz do repositório ou em qualquer
  pasta acima do target ou das dependências dele;
- os arquivos da raiz do bounded context (pasta em `apps/` que agrupa targets), fora a
  documentação do topo dela.

São os arquivos que o plano já tratava como entrada global (todos os targets) ou raiz de contexto
(os subtargets). Sem eles no hash, subir a versão central de um pacote passava nos testes, mas a
main reaproveitava a imagem antiga e a correção não chegava a produção. `hermes.yml`, `.hermes/` e
`.github/` continuam fora: não entram na imagem.

*Invalidação única.* Ao atualizar o engine, o hash muda uma vez para os targets de repositórios que
têm algum desses arquivos. Nos demais (e no target da raiz), o hash é o mesmo e o cache continua
valendo. No primeiro push que selecionar esses targets (o próprio PR de atualização do engine
seleciona todos):
- a imagem é reconstruída com a mesma versão SemVer e sobe pela cadeia como qualquer build;
- se a versão já foi liberada, a entrega em produção sai sem tag nem Release, com o aviso de
  sempre (a etiqueta `vX.Y.Z` não é movida);
- as etiquetas `hash-` antigas ficam no registry sem uso.

*Continua fora do hash:* a imagem base por etiqueta móvel (`FROM sdk:8.0`) e outros arquivos da
raiz que o Dockerfile copie (por exemplo `package.json` ou `.npmrc` na raiz). Esses ainda
selecionam todos os targets para teste, mas não reconstroem a imagem.

*Versão.* A SemVer do target ainda conta só commits nas pastas dele (ADR 0013). Um PR que só muda
uma entrada compartilhada reconstrói a imagem, mas não sobe a versão.

**Atualização: prova.** A etiqueta `hash-` deixa de bastar: a main só reaproveita imagem que ela
comprovadamente construiu ([ADR 0029](0029-cache-e-producao-conferidos.md)).

**Atualização ([ADR 0028](0028-entrega-reconciliada.md)).** O hash de conteúdo, calculado do git,
também diz que targets ainda não chegaram ao primeiro ambiente. A etiqueta `hash-` não decide o que
entregar.
