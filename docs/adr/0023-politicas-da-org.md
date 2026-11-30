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
- **Impor** vem depois, com Terraform (provider `integrations/github`) no mesmo repositório
  das políticas, para cada regra que passar de `auditar` para `impor`.
- O `hermes setup org` continua dono do que é do Hermes em cada repo: o ruleset `hermes-main`
  e os Environments.
- Catálogos reais, com dados internos da empresa, ficam fora dos repositórios públicos; os
  exemplos usam a org fictícia `acme`.
- `administradores` no `hermes-org.yml` diz quem vê as políticas da org no portal.

**Consequências.** As regras mudam sem release do engine e podem ser testadas sozinhas
(`opa test`). O engine fica fino: um coletor e uma chamada ao OPA. Quem audita precisa de um
token com leitura da org (owner, para ver permissões e pacotes); sem acesso, o campo vira
`null` e a regra fica "a verificar".
