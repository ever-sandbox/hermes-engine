# 0022 — Modo desenvolvimento no repositório

**Contexto.** O modo desenvolvimento (ADR 0008) só existia na org inteira. Um projeto novo, com
uma pessoa só, precisa avançar até produção sem uma segunda aprovadora, e depois sair do modo,
sem afrouxar os outros repositórios da org.

**Decisão.** Bloco `modo_dev` no `hermes.yml` (mesmos campos da org: `expira`, no máximo 90
dias, e `motivo`).
- Só vale se a org permitir: `governanca.modo_dev_no_repo: true` no `hermes-org.yml`. Sem a
  permissão, o bloco é ignorado com o aviso `DEV004`.
- É lido do `hermes.yml` confiável: o da branch base no PR e na fila de merge, o da `main` na
  entrega. Um PR que liga o modo não se aprova sozinho; vale depois do merge.
- Ativo, mostra `DEV001` em toda execução; expirado (`DEV002`) ou longo demais (`DEV003`), é
  ignorado.
- O da org, se ativo, vale primeiro.
- `hermes init` cria o projeto já em modo desenvolvimento por 90 dias (`--dias-modo-dev` muda
  o prazo, `--sem-modo-dev` desliga).

Para sair do modo: um PR que apaga o bloco `modo_dev`. Depois do merge, produção volta a exigir
a aprovação de outra pessoa.

**Consequências.** Cada projeto pode começar sozinho e sair do modo no seu tempo, de forma
visível e com prazo. A plataforma controla quem pode usar (a permissão na org) e o prazo máximo.

**Atualização.** Ligar ou renovar pede um aprovador da org no próprio PR (GOV010), e o total de dias é
acumulado ([ADR 0030](0030-quem-pode-aprovar.md)).
