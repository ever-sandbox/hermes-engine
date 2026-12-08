# Roadmap: catálogo de pipelines

Estado do engine em relação ao catálogo de pipelines do padrão de monorepo.

| # | Pipeline | Estado | Onde |
|---|---|---|---|
| 1 | pr-validacao | ✅ targets afetados, compliance, secrets, sast, testes por target | `hermes ci` (PR, merge queue) |
| 2 | pr-preview | ⏳ | — |
| 3 | build | ✅ imagem por target uma vez, por digest, só em push confiável | `hermes ci --execute` |
| 4 | entrega-continua | ✅ promoção automática para o 1º ambiente + smoke + rollback automático; promoção sob demanda (`hermes-promover`, ADR 0019) | `hermes promote` |
| 5 | build-completo-noturno | 🟡 execução completa sem base já suportada; falta o agendamento no caller | evento `schedule` |
| 6 | candidata | ✅ manifesto imutável dos digests que diferem de prod, numerado (ADR 0012), com a etiqueta `vX.Y.Z-rc.N` no registry (`crane tag`, mesmo digest); falta CHANGELOG | `hermes promote` |
| 7 | uat | ✅ aceite = APPROVED no PR da candidata por `aceite` (ACE001); prod só com candidata aceita (REL002) | `hermes ci` |
| 8 | prd | ✅ PR de digest com aprovação de não-autor (PRD001); modo dev temporário | `hermes promote` + `hermes ci` |
| 9 | rollback | ✅ automático (smoke) e manual (`hermes-rollback`), sempre por PR | `hermes rollback` |
| 10 | config-validacao | ✅ contratos; overlays do target alterado com `kustomize build` + `kubeconform -strict` (CFG010) e só digest (CFG011) | `hermes ci` |
| 11 | seg-varredura-continua | ⏳ | — |
| 12 | dep-atualizacao | ⏳ | — |
| 13 | img-base-reconstrucao | ⏳ | — |
| 14 | tpl-publicacao | 🟡 `hermes init` e templates versionados com o engine | `hermes init` |
| 15 | pol-conformidade | ✅ rulesets, ambientes, variables e auto-merge | `hermes setup org` |
| 16 | higiene | ⏳ | — |
| 17 | metricas-e-ensaios | ⏳ | — |

Gates executados: compliance, secrets (gitleaks), sast (Semgrep), test, vulnerability (Trivy deps), sca (Trivy licenças), sbom (Syft, CycloneDX), signature (cosign keyless, ADR 0011). Pendente: dast.

Linha de manutenção `release/<alvo>/X.Y` (só PATCH, upstream first, ADR 0026): ✅ no engine, desligada por padrão; falta a validação ponta a ponta no GitHub.

Próximos passos: bloqueio de escrita das tags no registry, SBOM por imagem (atestação cosign), Kyverno `verifyImages`.
