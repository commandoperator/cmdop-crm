#!/usr/bin/env bash
# backup.sh INSTANCE OUT_DIR   Dump one private instance's database and prove the dump restores.
# Runs on the Docker host. Reads the live database only; restores into a disposable PostgreSQL without a network.
# Keeps the dump only when the restored tables, rows, owners and grants equal the source. Prints counts, never rows.
set -euo pipefail; umask 077
[[ $# == 2 && $1 =~ ^[a-z][a-z0-9-]{0,40}$ && $2 == /* ]] || { echo "usage: backup.sh INSTANCE /absolute/out-dir" >&2; exit 2; }
project=crm-instance-$1 out=$2 lab= work=
source=$(docker ps -q --filter "label=com.docker.compose.project=$project" --filter label=com.docker.compose.service=postgres)
[[ -n $source && $source != *$'\n'* ]] || { echo "$project has no single running postgres" >&2; exit 1; }
image=$(docker inspect "$source" --format '{{.Image}}')
mkdir -p "$out"; work=$(mktemp -d "$out/.work.XXXXXX")
trap '[[ -z $lab ]] || docker rm -fv "$lab" >/dev/null; rm -rf -- "$work"' EXIT

facts() {  # container: one line per table (rows, owner, grants), then the columns' digest
  docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$1" sh -ec 'psql -XqAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
SELECT c.relname, (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM %I.%I', n.nspname, c.relname), true, true, '')))[1],
       pg_get_userbyid(c.relowner), (SELECT string_agg(a::text, ',' ORDER BY a::text) FROM unnest(c.relacl) a)
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind = 'r' ORDER BY 1;
SELECT 'columns', md5(string_agg(a.attrelid::regclass || '.' || a.attname || ' ' || format_type(a.atttypid, a.atttypmod) || ' '
       || a.attnotnull || ' ' || coalesce((SELECT string_agg(x::text, ',' ORDER BY x::text) FROM unnest(a.attacl) x), ''), ';' ORDER BY a.attrelid::regclass::text, a.attnum))
  FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname = 'public' AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped;
SQL
}

for try in 1 2 3; do  # a write during the dump makes the comparison meaningless: take it again
  facts "$source" > "$work/before"
  docker exec "$source" sh -ec 'pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "$work/dump"
  facts "$source" > "$work/after"
  cmp -s "$work/before" "$work/after" && break
  [[ $try != 3 ]] || { echo "the database kept changing during the dump" >&2; exit 1; }
done

read -r user name < <(docker exec "$source" sh -c 'echo "$POSTGRES_USER $POSTGRES_DB"')
lab=$(docker run -d --pull=never --network none --memory 768m --label "crm-backup-test=$project" --tmpfs /var/lib/postgresql/data:size=2g \
  -e POSTGRES_HOST_AUTH_METHOD=trust -e "POSTGRES_USER=$user" -e "POSTGRES_DB=$name" "$image")
ready=; for _ in $(seq 60); do docker exec "$lab" pg_isready -q -h 127.0.0.1 -U "$user" -d "$name" && { ready=1; break; }; sleep 1; done
[[ -n $ready ]] || { echo "the test database did not start" >&2; exit 1; }
docker exec "$source" sh -ec 'psql -XqAt -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT format('"'CREATE ROLE %I NOLOGIN;'"', rolname) FROM pg_roles WHERE rolname !~ '"'^pg_'"' AND rolname <> current_user"' \
  | docker exec -i "$lab" psql -Xq -v ON_ERROR_STOP=1 -U "$user" -d "$name"
docker exec -i "$lab" pg_restore --exit-on-error --single-transaction --clean --if-exists -U "$user" -d "$name" < "$work/dump"
facts "$lab" > "$work/restored"
cmp -s "$work/before" "$work/restored" || { echo "FAIL the restored database differs" >&2; diff "$work/before" "$work/restored" | cut -d'|' -f1 | head -5 >&2; exit 1; }

file=$out/$1-$(date -u +%Y%m%dT%H%M%SZ).dump; mv -n "$work/dump" "$file"
echo "PASS $1 tables=$(($(wc -l < "$work/before") - 1)) rows=$(awk -F'|' '$1 != "columns" {n += $2} END {print n}' "$work/before") bytes=$(stat -c %s "$file") sha256=$(sha256sum "$file" | cut -c1-64) $file"
