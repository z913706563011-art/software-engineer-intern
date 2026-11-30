#!/usr/bin/env bash
set -euo pipefail
repo=$(cd "$(dirname "$0")/../../.." && pwd)
runtime=$(mktemp -d "$repo/.superpowers/sdd/audit-handoff/compose.XXXXXXXX")
evidence="$repo/.superpowers/sdd/audit-handoff/compose-live"
mkdir -p "$runtime/backups" "$evidence"
cd "$repo/q3_deploy"
cp .env.example "$runtime/deploy.env"
python3 scripts/configure_staff.py --env-file "$runtime/deploy.env" --identity-file "$runtime/identities.json" > "$evidence/setup.json"
export COMPOSE_ENV_FILES="$runtime/deploy.env"
export COMPOSE_PROJECT_NAME="audit-$(basename "$runtime" | tr '[:upper:].' '[:lower:]-')"
export PORT=0 BACKUP_DIR="$runtime/backups" SEED_SAMPLE=1
docker ps -q > "$runtime/existing"
cleanup() {
    code=$?
    trap - EXIT
    set +e
    docker compose logs --no-color > "$evidence/compose.log" 2>&1
    docker compose down --volumes --timeout 5 > "$evidence/cleanup.log" 2>&1
    down_code=$?
    docker ps -q > "$runtime/remaining"
    docker ps -aq --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" > "$runtime/owned"
    docker volume ls -q --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" > "$runtime/volumes"
    python3 - "$runtime" "$evidence" "$code" "$down_code" <<'PY'
import json, pathlib, sys
r,e=map(pathlib.Path,sys.argv[1:3])
preserved=set((r/'existing').read_text().split()) <= set((r/'remaining').read_text().split())
owned=(r/'owned').read_text().split(); volumes=(r/'volumes').read_text().split()
passed=sys.argv[3:]==['0','0'] and preserved and not owned and not volumes
result=dict(passed=passed,main_exit=int(sys.argv[3]),cleanup_exit=int(sys.argv[4]),existing_containers_preserved=preserved,remaining_owned_containers=owned,remaining_owned_volumes=volumes)
(e/'result.json').write_text(json.dumps(result,indent=2)); print(json.dumps(result))
if not passed: sys.exit(1)
PY
    check_code=$?
    if [[ $code == 0 ]]; then code=$check_code; fi
    exit "$code"
}
trap cleanup EXIT
docker compose config --quiet
docker compose up --build -d --wait --wait-timeout 180 > "$evidence/build-start.log" 2>&1
export BASE="http://$(docker compose port nginx 80)"
docker compose exec -T nginx nginx -t > "$evidence/nginx.log" 2>&1
# Tokens stay in this host process; do not pass them into the API container.
eval "$(python3 - "$runtime/deploy.env" <<'PY'
import sys
sys.path.insert(0,'scripts')
from staff_config import load_staff_tokens
for role, token in load_staff_tokens(sys.argv[1]).items():
    print('export STAFF_'+role.upper()+'_TOKEN='+token)
PY
)"
python3 - "$BASE" <<'PY'
import sys
from urllib.request import Request,urlopen
from urllib.error import HTTPError
base=sys.argv[1]
for path in ('/api/health','/api/ready'):
    with urlopen(base+path,timeout=5) as r: assert r.status==200
try: urlopen(base+'/api/batches/unknown',timeout=5); raise AssertionError('anonymous access')
except HTTPError as e: assert e.code==401
try: urlopen(Request(base+'/api/batches',data=b'x'*(10*1024*1024+1)),timeout=10); raise AssertionError('body limit')
except HTTPError as e: assert e.code==413
PY
bash scripts/smoke_test.sh > "$evidence/smoke.log" 2>&1
cat > "$runtime/snapshot.py" <<'PY'
import hashlib,json,os,sqlite3
with sqlite3.connect(os.environ['DATABASE_PATH']) as db:
    tables=('batches','cases','exports','export_cases','integration_attempts','metadata','ocr_jobs','review_events','review_history_gaps')
    content={table:[list(row) for row in db.execute('SELECT * FROM '+table+' ORDER BY rowid')] for table in tables}
    payload=json.dumps(content,sort_keys=True,default=lambda b:b.hex()).encode()
    print(json.dumps(dict(counts={k:len(v) for k,v in content.items()},sha256=hashlib.sha256(payload).hexdigest())))
PY
snapshot() { docker compose exec -T api python - < "$runtime/snapshot.py"; }
offline_snapshot() { docker compose run --rm --no-deps -T api python - < "$runtime/snapshot.py"; }
snapshot > "$evidence/before-restart.json"
docker compose restart api nginx > "$evidence/restart.log" 2>&1
docker compose up -d --wait --wait-timeout 100 >> "$evidence/restart.log" 2>&1
snapshot > "$evidence/after-restart.json"
cmp "$evidence/before-restart.json" "$evidence/after-restart.json"
for i in {1..9}; do bash scripts/backup.sh > "$evidence/backup-$i.json"; done
snapshot > "$evidence/backup-source.json"
snapshot_name=$(python3 - "$evidence/backup-9.json" <<'PY'
import json,sys
r=json.load(open(sys.argv[1])); assert len(r['retained'])==7 and len(r['before_retention'])==8; print(r['backup'])
PY
)
if bash scripts/restore.sh "$snapshot_name" > "$evidence/running-restore.log" 2>&1; then exit 1; fi
if bash scripts/migrate.sh no.sqlite3 new.sqlite3 > "$evidence/running-migrate.log" 2>&1; then exit 1; fi
if bash scripts/migrate.sh --capture final.sqlite3 > "$evidence/running-capture.log" 2>&1; then exit 1; fi
docker compose stop nginx api > "$evidence/stop.log" 2>&1
touch "$BACKUP_DIR/empty.sqlite3"
if bash scripts/restore.sh empty.sqlite3 > "$evidence/invalid-restore.log" 2>&1; then exit 1; fi
offline_snapshot > "$evidence/rejected-restore-target.json"
cmp "$evidence/backup-source.json" "$evidence/rejected-restore-target.json"
bash scripts/restore.sh "$snapshot_name" > "$evidence/restore.json"
offline_snapshot > "$evidence/restored.json"
cmp "$evidence/backup-source.json" "$evidence/restored.json"
python3 - "$repo" "$BACKUP_DIR" <<'PY'
import hashlib,pathlib,sqlite3,sys
root,backups=map(pathlib.Path,sys.argv[1:])
with sqlite3.connect(backups/'old.sqlite3') as db:
    db.executescript((root/'q1_api/tests/fixtures/schema_v1.sql').read_text())
    db.execute("INSERT INTO batches VALUES ('OLD',1,1,0,'[]')")
    db.execute("INSERT INTO cases(case_id,batch_id,source_line,case_ref,applicant_name,id_number,dob,issue_date,image_ref,status) VALUES('OLD-C','OLD',2,'OLD-R','Test','TEST-ID-1','1990-01-01','2020-01-01','image.jpg','stage1_approved')")
(backups/'old.sha256').write_text(hashlib.sha256((backups/'old.sqlite3').read_bytes()).hexdigest())
PY
# This volume belongs only to this test. Install frozen v1 data and simulate
# a final commit that did not exist in the earlier online snapshot.
docker compose run --rm --no-deps -T api python - <<'PY'
from contextlib import closing
import os,sqlite3
with closing(sqlite3.connect('/backups/old.sqlite3')) as saved, closing(sqlite3.connect(os.environ['DATABASE_PATH'])) as live:
    saved.backup(live)
    with live:
        live.execute("INSERT INTO metadata VALUES('final_receipt','committed-after-earlier-snapshot')")
PY
bash scripts/migrate.sh --capture final-v1.sqlite3 > "$evidence/final-capture.json"
mkdir -p "$runtime/rollback"
cp "$BACKUP_DIR/final-v1.sqlite3" "$runtime/rollback/final-v1.sqlite3"
cmp "$BACKUP_DIR/final-v1.sqlite3" "$runtime/rollback/final-v1.sqlite3"
bash scripts/migrate.sh final-v1.sqlite3 migrated.sqlite3 > "$evidence/migrate.json"
if bash scripts/migrate.sh final-v1.sqlite3 migrated.sqlite3 > "$evidence/no-overwrite.log" 2>&1; then exit 1; fi
python3 - "$BACKUP_DIR" <<'PY'
import hashlib,pathlib,sqlite3,sys
p=pathlib.Path(sys.argv[1]); assert hashlib.sha256((p/'old.sqlite3').read_bytes()).hexdigest()==(p/'old.sha256').read_text()
with sqlite3.connect(p/'migrated.sqlite3') as db:
    assert db.execute('SELECT count(*) FROM review_events').fetchone()[0]==0
    assert db.execute('SELECT count(*) FROM review_history_gaps').fetchone()[0]==1
    assert db.execute("SELECT value FROM metadata WHERE key='final_receipt'").fetchone()[0]=='committed-after-earlier-snapshot'
PY
bash scripts/restore.sh migrated.sqlite3 > "$evidence/migrated-restore.json"
SEED_SAMPLE=0 docker compose up -d --wait --wait-timeout 100 > "$evidence/legacy-start.log" 2>&1
export BASE="http://$(docker compose port nginx 80)"
python3 - "$BASE" "$evidence" <<'PY'
import json,os,pathlib,sys
from urllib.request import Request,urlopen
from urllib.error import HTTPError
base,e=sys.argv[1],pathlib.Path(sys.argv[2])
auth={'Authorization':'Bearer '+os.environ['STAFF_SUPERVISOR_TOKEN']}
with urlopen(Request(base+'/api/cases/OLD-C/reviews',headers=auth),timeout=5) as r:
    history=json.load(r); assert not history['history_complete'] and history['items']==[]
try:
    urlopen(Request(base+'/api/cases/OLD-C/review',data=b'{"stage":2,"decision":"approve"}',headers={**auth,'Content-Type':'application/json'}),timeout=5)
    raise AssertionError('legacy identity bypass')
except HTTPError as error: assert error.code==409
counts=json.loads((e/'restored.json').read_text())['counts']; assert counts['cases']==86 and counts['review_events']==2
(e/'operations.json').write_text(json.dumps(dict(public_probes=200,unauthenticated_business=401,nginx_body_limit=413,authenticated_smoke=True,audit_retained_after_restart=True,backup_count=7,invalid_restore_unchanged=True,valid_restore_identical=True,migration_source_unchanged=True,migration_no_overwrite=True,final_commit_captured=True,independent_rollback_copy=True,legacy_history_not_invented=True,legacy_second_review=409),indent=2))
PY
