# 0023 — Políticas da organização

**Contexto.** A org tem uma política de uso do GitHub (nomes, permissões, proteção de branch,
segurança, ciclo de vida). Conferir isso à mão não escala, e regras escritas dentro do engine
ficariam presas a uma versão do Hermes e a uma org.

**Decisão.** As políticas ficam fora do engine, no repositório `hermes-politicas`:
- um **catálogo** YAML (`catalogo.yml`) escrito por pessoas: regras, nível, porquê e
  parâmetros da org;
- as **checagens** em OPA/Rego, uma por pacote, e o `relatorio` que junta tudo.

O Hermes não tem nenhuma regra. `hermes politicas auditar` só **coleta** o estado da org, com
chamadas GET (contrato `estado.json` v1), entrega catálogo e estado ao OPA (imagem fixada por
digest) e grava o relatório (`conformidade.json`) como veio. O que a API não devolve vira
`null`, e a checagem mostra "não foi possível verificar", nunca um valor inventado.
- Auditar não reprova: o comando sai com 0 mesmo com regras não conformes.
- **Impor** é com Terraform (provider `integrations/github`, versão fixada), em
  `hermes-politicas/terraform/`: um módulo por regra (`modulos/gov-<dominio>-<nnn>-*`) e uma
  raiz que liga só as regras com `modo.atual: impor`. Os valores vêm de um `tfvars` gerado do
  catálogo (`policy/tfvars.rego`); tfvars e state reais ficam fora dos repositórios públicos.
  Uma regra só passa para `impor` depois de 30 dias auditada, com o `plan` revisado.
- Divisão de dono: o Terraform cuida do **nível da org** (configurações, permissões do
  Actions, rulesets da org como piso de BR-001 a BR-003); o `hermes setup org` continua dono
  do que é do Hermes em cada repo (ruleset `hermes-main`, Environments, variables, secret
  scanning nos repos existentes). Regras por repo (nomes, arquivos) e as que o GitHub não
  impõe ficam só na auditoria.
- Catálogos reais, com dados internos da empresa, ficam fora dos repositórios públicos; os
  exemplos usam a org fictícia `acme`.
- `administradores` no `hermes-org.yml` diz quem vê as políticas da org no portal.

**Consequências.** As regras mudam sem release do engine e podem ser testadas sozinhas
(`opa test`). O engine fica fino: um coletor e uma chamada ao OPA. Quem audita precisa de um
token com leitura da org (owner, para ver permissões e pacotes); sem acesso, o campo vira
`null` e a regra fica "a verificar".
