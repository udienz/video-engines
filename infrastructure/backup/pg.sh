# Sourced by backup.sh and verify-restore.sh.
#
# Runs a PostgreSQL client tool. With VE_PG_CONTAINER set to the name of the running database
# container, the tool runs inside it: that is always the server's own version, and nothing has to
# be installed on the host. Without it, the host's tool is used, and it must be the server's major
# version or newer (pg_dump refuses an older client).
pg() {
  local tool=$1
  shift
  if [[ -n "${VE_PG_CONTAINER:-}" ]]; then
    docker exec -i -e PGUSER -e PGDATABASE -e PGPASSWORD "$VE_PG_CONTAINER" "$tool" "$@"
  else
    "$tool" "$@"
  fi
}

# pg_require <tool>...: fail early when the way chosen above cannot run.
pg_require() {
  if [[ -n "${VE_PG_CONTAINER:-}" ]]; then
    command -v docker >/dev/null
    docker exec "$VE_PG_CONTAINER" true
  else
    local tool
    for tool in "$@"; do command -v "$tool" >/dev/null; done
  fi
}
