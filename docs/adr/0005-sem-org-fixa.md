# 0005 — Nenhum nome de org no código

**Contexto.** Org, registry e runner escritos direto no código amarram a plataforma a um lugar
e, num repo público, vazam informação interna.

**Decisão.** Tudo que é específico de org mora no `hermes-org.yml` (repo `.github`). Os
exemplos usam a org fictícia `acme`. O guard `literals` reprova termos proibidos, que vêm de
um secret ou de um arquivo local não versionado, nunca do repo.

**Consequências.** Levar o Hermes para outra org = `hermes setup org` + `hermes init`, sem
editar código.

**Atualização: org ilegível é falha fechada.** No GitHub Actions, se o `hermes-org.yml` do repo
`.github` não puder ser lido (arquivo ou repo ausente, sem acesso, erro da API, job sem token), o
`hermes ci`, o `promote` e o `rollback` param com código 4 e a explicação. Antes seguiam com os
pisos padrão, sem os aprovadores da org e sem a identidade de assinatura.
- **Desistência explícita.** Quem usa o Hermes sem org de propósito cria a variable do Actions
  `HERMES_SEM_ORG=true` (no repositório ou na org). Ela vale apenas quando
  o arquivo não existe (404): org legível sempre prevalece, e erro de acesso ou da API continua
  parando. Sem org, valem os padrões do contrato.
- **Fora do Actions** nada muda: o comando local segue sem org (ou com `--org`).
- **Assinatura exigida sem identidade** (nem `engine.repo` da org, nem a variable
  `HERMES_ENGINE_REPO`) reprova com SIG001/SIG002, em vez de "não aplicável".
  - Quem tem escrita num repositório cria variables nele (documentação do GitHub); na org, só quem a
    administra. Por isso ela **não vale** onde a App Hermes Leitura está configurada (prova que há org), e
    um PAT só dispensa o `permitir_pat` se o dono é um usuário, se o `.github` é legível e não tem o
    arquivo, ou se a variable foi criada **na org**. Token de App é sempre aceito.
  - O que não dá para distinguir: o valor que chega ao job não diz se veio da org ou do repositório, e o
    `GITHUB_TOKEN` não lê variables. Com `.github` privado, configure a App Leitura.
- **Org com `.github` privado.** O `GITHUB_TOKEN` do job não lê outro repositório privado: configure a App
  Hermes Leitura (ADR 0027).
- O comentário do PR não depende da org: sem ela, sai com a identidade padrão.
