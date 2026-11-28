# Roadmap: catálogo de pipelines

Estado do engine em relação ao catálogo de pipelines do padrão de monorepo.

| # | Pipeline | Estado | Onde |
|---|---|---|---|
| 1 | pr-validacao | ✅ targets afetados, compliance, secrets, sast, testes por target | `hermes ci` (PR, merge queue) |
| 2 | pr-preview | ⏳ | — |
| 3 | build | ✅ imagem por target uma vez, por digest, só em push confiável | `hermes ci --execute` |
| 4 | entrega-continua | ✅ promoção automática para o 1º ambiente + smoke + rollback automático | `hermes promote` |
| 5 | build-completo-noturno | 🟡 execução completa sem base já suportada; falta o agendamento no caller | evento `schedule` |
| 6 | candidata | ⏳ | — |
| 7 | uat | ⏳ | — |
| 8 | prd | ✅ PR de digest com aprovação de não-autor (PRD001); modo dev temporário | `hermes promote` + `hermes ci` |
| 9 | rollback | ✅ automático (smoke) e manual (`hermes-rollback`), sempre por PR | `hermes rollback` |
| 10 | config-validacao | 🟡 contratos validados; `kustomize build` dos overlays pendente | `hermes validate` |
| 11 | seg-varredura-continua | ⏳ | — |
| 12 | dep-atualizacao | ⏳ | — |
| 13 | img-base-reconstrucao | ⏳ | — |
| 14 | tpl-publicacao | 🟡 `hermes init` e templates versionados com o engine | `hermes init` |
| 15 | pol-conformidade | ✅ rulesets, ambientes, variables e auto-merge | `hermes setup org` |
| 16 | higiene | ⏳ | — |
| 17 | metricas-e-ensaios | ⏳ | — |

Gates executados: compliance, secrets (gitleaks), sast (Semgrep), test, vulnerability (Trivy deps), sca (Trivy licenças), sbom (Syft, CycloneDX), signature (cosign keyless, ADR 0011). Pendente: dast.

Próximos passos: candidata/uat, SBOM por imagem (atestação cosign), Kyverno `verifyImages`.
