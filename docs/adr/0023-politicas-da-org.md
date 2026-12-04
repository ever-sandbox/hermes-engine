# 0023 — Políticas da organização

**Contexto.** A org tem uma política de uso do GitHub (nomes, permissões, proteção de branch,
segurança, ciclo de vida). Conferir isso à mão não escala, e regras escritas dentro do engine
ficariam presas a uma versão do Hermes e a uma org.

**Decisão.** As políticas ficam fora do engine, no repositório `hermes-politicas`:
- um **catálogo** YAML (`catalogo.yml`) escrito por pessoas: regras, nível, porquê e
  parâmetros da org;
- as **checagens** em OPA/Rego, uma por pacote, e o `relatorio` que junta tudo.

O Hermes não tem nenhuma regra. `hermes politicas auditar` só **coleta** o estado da org, com
chamadas GET (contrato `estado.json` v2), entrega catálogo e estado ao OPA (imagem fixada por
digest) e grava o relatório (`conformidade.json`) como veio, acrescido da **proveniência**
(versão do engine, commit e hash das regras, hash do catálogo e do estado). O que a API não
devolve vira `null` e a regra fica `a_verificar`, nunca um valor inventado.
- **Coleta parcial nunca parece conformidade.** O estado traz quantos repositórios a org diz
  ter e quantos foram vistos; se os números diferem, ou se o total não é visível, as regras de
  repositório ficam no máximo `a_verificar`. O mesmo vale para tipo de pacote não lido, lista
  cortada, proteção que o token não lê (rulesets ou clássica) e 404 que pode ser falta de acesso.
- **Fatos, não julgamento.** A coleta diz de onde vem cada proteção, quem pode passar por cima
  (`bypass`), qual App publica cada check e se a tag do engine usada nos workflows está coberta
  por ruleset. Se isso basta, quem decide é o Rego.
- **Contrato.** A v2 só acrescenta campos à v1: regras antigas leem o estado novo, e regras
  novas leem o antigo (sem a seção `coleta`, ficam `a_verificar`). O relatório segue na
  `version: 1` com campos opcionais.
- **Validade.** As regras põem `valido_ate` no relatório (padrão: 7 dias, do catálogo). Quem
  mostra o relatório avisa quando passou. `--historico DIR` guarda uma cópia datada por
  auditoria, para provar há quanto tempo uma regra é auditada; fica fora de repositório público.
- Auditar não reprova: o comando sai com 0 mesmo com regras não conformes.
- **Impor** é com Terraform (provider `integrations/github`, versão fixada), em
  `hermes-politicas/terraform/`: um módulo por regra (`modulos/gov-<dominio>-<nnn>-*`) e uma
  raiz que liga só as regras com `modo.atual: impor`. Os valores vêm de um `tfvars` gerado do
  catálogo (`policy/tfvars.rego`); tfvars e state reais ficam fora dos repositórios públicos.
  Uma regra só passa para `impor` depois de 30 dias auditada, com o `plan` revisado.
- Divisão de dono: o Terraform cuida do **nível da org** (configurações, permissões do
  Actions, rulesets da org como piso de BR-001 a BR-003, só nos repositórios governados
  listados no catálogo); o `hermes setup org` continua dono do que é do Hermes em cada repo
  (rulesets `hermes-main`, `hermes-linhas`, `hermes-org` no `.github` e `hermes-tags` no engine;
  Environments das etapas e das Apps; variables; secret scanning nos repos existentes). Os
  revisores dos environments de produção são do administrador de cada repositório. Regras por repo (nomes, arquivos) e as que o GitHub não
  impõe ficam só na auditoria.
- Catálogos reais, com dados internos da empresa, ficam fora dos repositórios públicos; os
  exemplos usam a org fictícia `acme`.
- `administradores` no `hermes-org.yml` diz quem vê as políticas da org no portal.

**Consequências.** As regras mudam sem release do engine e podem ser testadas sozinhas
(`opa test`). O engine fica fino: um coletor e uma chamada ao OPA. Quem audita precisa de um
token com leitura da org (owner, para ver permissões e pacotes); sem acesso, o campo vira
`null` e a regra fica "a verificar". Um token que não administra a org não vê membros e times
ocultos: nesse caso essas listas também viram `null`. O que uma action de terceiro usa por
dentro não é lido.
