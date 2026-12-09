# ADRs

Formato curto: **Contexto**, **Decisão**, **Consequências**. Numeração sequencial; um ADR
aceito não é editado: é substituído por outro.

| # | Título | Estado |
|---|---|---|
| [0001](0001-orquestrador-fino.md) | Orquestrador fino, lógica no engine | aceito |
| [0002](0002-contratos-unicos.md) | Contratos únicos gerados dos modelos | aceito |
| [0003](0003-governanca-da-base.md) | Governança lida da branch base | aceito |
| [0004](0004-so-endurece.md) | Política "só endurece" entre org e repo | aceito |
| [0005](0005-sem-org-fixa.md) | Nenhum nome de org no código | aceito |
| [0006](0006-status-hermes-ci.md) | "Hermes CI" como commit status publicado pelo engine | aceito |
| [0007](0007-promocao-por-pr.md) | Promoção por PR de digest | aceito |
| [0008](0008-modo-desenvolvimento.md) | Modo desenvolvimento (autoaprovação temporária) | aceito |
| [0009](0009-ids-do-padrao-de-monorepo.md) | IDs e descoberta de targets pelo padrão de monorepo | aceito |
| [0010](0010-smoke-e-rollback.md) | Smoke depois da promoção e rollback por PR | aceito |
| [0011](0011-assinatura-de-imagens.md) | Assinatura keyless das imagens e verificação na promoção | aceito (branch e evento: 0027) |
| [0012](0012-candidata-e-aceite.md) | Candidata e aceite (UAT) antes da produção | aceito |
| [0013](0013-semver-por-target.md) | SemVer por target a partir dos commits | aceito |
| [0014](0014-cache-por-conteudo.md) | Imagem reaproveitada pelo hash de conteúdo | aceito |
| [0015](0015-imagem-com-id-do-target.md) | Imagem com o ID do target | aceito |
| [0016](0016-squash-congelamento-e-docs.md) | Squash pelo PR, ambiente congelado e docs fora do hash | aceito |
| [0017](0017-identidade-visual-nos-prs.md) | Identidade visual do Hermes nos PRs | aceito |
| [0018](0018-fila-de-merge.md) | Fila de merge reavalia o PR contra a main atual | aceito |
| [0019](0019-promocao-sob-demanda.md) | Promoção sob demanda pelo workflow_dispatch | aceito |
| [0020](0020-hotfix.md) | Hotfix: correção urgente direto para produção | aceito (linhas: 0026) |
| [0021](0021-build-no-pr.md) | Build da imagem sem publicar no PR | aceito |
| [0022](0022-modo-dev-no-repo.md) | Modo desenvolvimento no repositório | aceito |
| [0023](0023-politicas-da-org.md) | Políticas da organização fora do engine (OPA) | aceito |
| [0024](0024-notificacoes-no-teams.md) | Notificações no Teams | aceito (canais e config: 0025) |
| [0025](0025-canais-do-teams-por-contexto.md) | Canais do Teams por contexto (org → repo → target) | aceito |
| [0026](0026-linha-de-manutencao.md) | Linha de manutenção `release/X.Y` | aceito |
| [0027](0027-github-apps.md) | GitHub Apps no lugar do PAT, com PAT de reserva | aceito |
| [0028](0028-entrega-reconciliada.md) | Entrega calculada da main, sem perda nem regressão | aceito |
| [0029](0029-cache-e-producao-conferidos.md) | Cache com prova e produção conferida pelo render | aceito |
| [0030](0030-quem-pode-aprovar.md) | Quem pode aprovar: quatro olhos e ciclo protegido pela org | aceito |
| [0031](0031-implantacao-confirmada.md) | Implantação confirmada pelo GitHub Deployments | aceito |
| [0032](0032-um-job-por-gate.md) | Um job por gate, com saída completa e status que diz o gate | aceito |
| [0033](0033-versao-e-conteudo.md) | Versão é conteúdo, imagem é digest | aceito |
| [0034](0034-promocao-legivel.md) | Promoção legível, com os 5 PRs | aceito |
| [0035](0035-garantias-trunk-based.md) | Garantias trunk-based e métricas DORA | aceito |
| [0036](0036-ciclo-de-vida-e-operacao.md) | Ciclo de vida e operação do próprio Hermes | aceito |
| [0037](0037-migracoes-de-banco-no-argo.md) | Migrações de banco (Liquibase) rodadas pelo Argo CD | aceito |
| [0038](0038-criacao-de-repositorios.md) | Criação de repositórios pelo Hermes (`hermes novo`) | proposto |
| [0039](0039-imagem-por-repositorio.md) | Imagem com o nome do repositório | aceito |
| [0040](0040-fila-de-merge-por-repositorio.md) | Fila de merge escolhida pelo repositório | aceito |
