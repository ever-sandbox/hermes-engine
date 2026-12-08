#!/bin/sh
# hermes-banco: roda as migrações Liquibase de um target dentro do cluster (ADR 0037).
#
#   validate -> status -> plano:   update-sql (só mostra o SQL; não muda o banco)
#                         aplicar: tag <versão> (se ainda não existe) -> update
#
# No fim, linhas "hermes-banco: ..." com o resumo (changeSets aplicados, duração, onde falhou).
# Referência completa: docs/referencia/banco.md no hermes-engine.
#
# Variáveis:
#   HERMES_BANCO_MODO        aplicar (padrão) | plano
#   HERMES_BANCO_CHANGELOG   changelog relativo a HERMES_BANCO_RAIZ (obrigatório), ex.:
#                            infra/database/liquibase/loja-api/changelog-master.xml
#   HERMES_BANCO_CONTEXTOS   --context-filter (ex.: dev); vazio = todos
#   HERMES_BANCO_LABELS      --label-filter (ex.: '!pos' no PreSync, 'pos' no PostSync)
#   HERMES_VERSAO            versão do target; vira a tag do Liquibase (obrigatória em aplicar)
#   HERMES_BANCO_URL         URL JDBC          } do Secret <target>-banco;
#   HERMES_BANCO_USUARIO     usuário de migração } nunca em argumento de linha de comando
#   HERMES_BANCO_SENHA       senha             }
#   HERMES_BANCO_RAIZ        raiz de busca (padrão /workspace, igual à raiz do repositório)
#
# Códigos de saída: 0 ok; 1 migração falhou; 2 configuração inválida.
set -u

say() { printf 'hermes-banco: %s\n' "$*"; }
config_error() { say "ERRO de configuração: $*"; exit 2; }

MODO="${HERMES_BANCO_MODO:-aplicar}"
RAIZ="${HERMES_BANCO_RAIZ:-/workspace}"
CHANGELOG="${HERMES_BANCO_CHANGELOG:-}"
CONTEXTOS="${HERMES_BANCO_CONTEXTOS:-}"
LABELS="${HERMES_BANCO_LABELS:-}"
VERSAO="${HERMES_VERSAO:-}"
LIQUIBASE="${HERMES_LIQUIBASE_BIN:-${LIQUIBASE_HOME:-/liquibase}/liquibase}"
TMP="${TMPDIR:-/tmp}"

# --- configuração ------------------------------------------------------------------------
case "$MODO" in
  aplicar | plano) ;;
  *) config_error "HERMES_BANCO_MODO='$MODO'; use 'aplicar' ou 'plano'." ;;
esac
[ -n "$CHANGELOG" ] || config_error "defina HERMES_BANCO_CHANGELOG (ex.: infra/database/liquibase/<target>/changelog-master.xml)."
case "$CHANGELOG" in
  /* | ../* | */../* | *..) config_error "HERMES_BANCO_CHANGELOG='$CHANGELOG' precisa ser relativo à raiz do repositório, sem '..'." ;;
esac
[ -f "$RAIZ/$CHANGELOG" ] || config_error "changelog '$CHANGELOG' não existe em $RAIZ (a imagem de migração copia a pasta do target para $RAIZ/infra/database/liquibase/<target>/)."
if [ "$MODO" = aplicar ] && [ -z "$VERSAO" ]; then
  config_error "defina HERMES_VERSAO (vira a tag do Liquibase, para rollback-to-tag)."
fi

# Credenciais só por variável de ambiente (o Liquibase lê LIQUIBASE_COMMAND_*).
[ -n "${HERMES_BANCO_URL:-}" ] && LIQUIBASE_COMMAND_URL="$HERMES_BANCO_URL"
[ -n "${HERMES_BANCO_USUARIO:-}" ] && LIQUIBASE_COMMAND_USERNAME="$HERMES_BANCO_USUARIO"
[ -n "${HERMES_BANCO_SENHA:-}" ] && LIQUIBASE_COMMAND_PASSWORD="$HERMES_BANCO_SENHA"
[ -n "${LIQUIBASE_COMMAND_URL:-}" ] || config_error "defina HERMES_BANCO_URL (chave 'url' do Secret <target>-banco)."
export LIQUIBASE_COMMAND_URL
[ -n "${LIQUIBASE_COMMAND_USERNAME:-}" ] && export LIQUIBASE_COMMAND_USERNAME
[ -n "${LIQUIBASE_COMMAND_PASSWORD:-}" ] && export LIQUIBASE_COMMAND_PASSWORD

# A raiz de busca é a raiz do repositório: o Liquibase grava o caminho do arquivo igual ao do
# repositório (infra/database/liquibase/<target>/...), e o histórico feito à mão é reconhecido.
export LIQUIBASE_SEARCH_PATH="$RAIZ"
export LIQUIBASE_ANALYTICS_ENABLED="${LIQUIBASE_ANALYTICS_ENABLED:-false}"
export LIQUIBASE_SHOW_BANNER="${LIQUIBASE_SHOW_BANNER:-false}"
cd "$RAIZ" || config_error "não consegui entrar em $RAIZ."

# --- execução ----------------------------------------------------------------------------
SAIDA="$TMP/hermes-banco.$$.log"
CODIGO="$TMP/hermes-banco.$$.rc"
trap 'rm -f "$SAIDA" "$CODIGO"' EXIT
INICIO=$(date +%s)

# Roda o Liquibase mostrando a saída na hora e guardando uma cópia para o resumo.
liquibase() {
  { "$LIQUIBASE" "$@" 2>&1; echo $? >"$CODIGO"; } | tee "$SAIDA"
  return "$(cat "$CODIGO")"
}

# Comandos que leem o changelog levam o arquivo e os filtros.
liquibase_changelog() {
  set -- "$@" "--changelog-file=$CHANGELOG"
  [ -n "$CONTEXTOS" ] && set -- "$@" "--context-filter=$CONTEXTOS"
  [ -n "$LABELS" ] && set -- "$@" "--label-filter=$LABELS"
  liquibase "$@"
}

duracao() { echo "$(($(date +%s) - INICIO))s"; }

falhou() {
  etapa="$1"
  onde=$(sed -n 's/.*Migration failed for changeset \([^ ]*\):$/\1/p' "$SAIDA" | head -n 1)
  motivo=$(sed -n 's/^ERROR: Exception Primary Reason: *//p' "$SAIDA" | head -n 1)
  [ -n "$motivo" ] || motivo=$(sed -n 's/^Unexpected error running Liquibase: *//p' "$SAIDA" | head -n 1)
  aplicados=$(sed -n 's/^Run: *\([0-9][0-9]*\)$/\1/p' "$SAIDA" | head -n 1)
  if [ -n "$onde" ]; then
    say "FALHOU no changeSet $onde, após $(duracao)."
    say "changeSets aplicados antes da falha: ${aplicados:-0} (cada changeSet é uma transação)."
  else
    say "FALHOU em '$etapa', após $(duracao)."
  fi
  [ -n "$motivo" ] && say "motivo: $motivo"
  say "a sincronização do Argo CD para aqui: a versão nova da aplicação não sobe."
  exit 1
}

say "modo $MODO; changelog $CHANGELOG; contextos '${CONTEXTOS:-todos}'; labels '${LABELS:-todos}'; versão '${VERSAO:--}'."

liquibase_changelog validate || falhou validate

liquibase_changelog status --verbose || falhou status
EM_DIA=$(grep -c " is up to date" "$SAIDA")
PENDENTES=$(sed -n 's/^\([0-9][0-9]*\) changesets* ha[sv]e* not been applied.*/\1/p' "$SAIDA" | head -n 1)
say "${PENDENTES:-0} changeSet(s) pendente(s)."

if [ "$MODO" = plano ]; then
  liquibase_changelog update-sql || falhou update-sql
  say "OK (plano): o SQL acima é o que 'aplicar' rodaria; nada foi alterado no banco. Duração $(duracao)."
  exit 0
fi

# O "tag" do Liquibase marca a última linha do DATABASECHANGELOG; sem changeSet novo ela é a
# mesma da versão anterior, e a tag nova apagaria a antiga. Por isso: só marca com algo a aplicar.
if [ "$EM_DIA" -gt 0 ]; then
  say "nada pendente: sem tag nova (a última tag continua valendo para esta versão)."
elif ! liquibase tag-exists "--tag=$VERSAO"; then
  falhou tag-exists
elif grep -q "already exists" "$SAIDA"; then
  say "tag '$VERSAO' já existe (marcada pelo PreSync ou numa sincronização anterior): segue sem marcar de novo."
else
  liquibase tag "--tag=$VERSAO" || falhou tag
  say "banco marcado com a tag '$VERSAO' (estado antes desta versão; desfazer = rollback-to-tag $VERSAO)."
fi

liquibase_changelog update || falhou update
APLICADOS=$(sed -n 's/^Run: *\([0-9][0-9]*\)$/\1/p' "$SAIDA" | head -n 1)
say "OK: ${APLICADOS:-0} changeSet(s) aplicado(s) em $(duracao)."
