#!/usr/bin/env bash
# Stage 15 D1 launcher: one path configuration for all terminals.
set -euo pipefail
umask 022
NAME=${1:-}
ACTION=${2:-}
[[ "$NAME" =~ ^d1-run[0-9]+$ ]] || { echo 'Usage: bash d1_run.sh d1-run06 {prepare|launch|check|collector|viewer|arm|ids|evidence}' >&2; exit 2; }
LAB=/mnt/c/Users/User/Documents/2026/2/sherlock-lab
STAGE="$LAB/rural-stage15"
RUN="$HOME/sherlock-runs/$NAME"
OBS="/run/wattson-rural-$NAME"
IDS="$RUN/ids"
WPY="$LAB/wattson-venv/bin/python3"
MLPY="$HOME/sherlock-m5-venv/bin/python"
PKG="$HOME/stage15-checkpoint"
ARTBASE="$HOME/wattson-runtime"
OFF="$STAGE/preflight02/preflight-report.json"
NATIVE="$STAGE/native-preflight01/native-preflight-report.json"
SCHEDULE_SHA=4de4354e3b41c6bd62b51a4e13dc26e01f77f46f1225757beb64829665117100
fail(){ printf 'PRECHECK FAILED: %s\n' "$*" >&2; exit 1; }
file(){ [[ -f "$1" && -r "$1" ]] || fail "Missing/unreadable file: $1"; }
fresh(){ [[ ! -e "$1" && ! -L "$1" ]] || fail "Already exists: $1 (preserve it; choose a fresh run if consumed)"; }
[[ $EUID != 0 ]] || fail 'Run this launcher as msk, without sudo; it elevates only the required commands.'
cd "$LAB" || fail "Lab unavailable: $LAB"

paths(){
  [[ -x "$WPY" && -x "$MLPY" ]] || fail 'Missing WATTSON or ML interpreter'
  local f
  for f in "$STAGE"/{prepare_d1,d1_extension,native_preflight,preflight_v2,capture_d1,observe_retry,ready_d1}.py \
    "$OFF" "$NATIVE" "$LAB/rural-stage9/reference.json" "$LAB/rural-stage13/launch_1s.py" \
    "$LAB/rural-stage13/live_m5.py" "$LAB/rural-stage8/scada_check.py" \
    "$LAB/wattson-backend-stage1/server_stage14.py" "$PKG/tools/auto_arm.py" "$PKG/tools/collect_evidence.sh"; do file "$f"; done
  [[ "$("$WPY" -I -c 'from importlib.metadata import version; print(version("c104"))')" == 2.3.0 ]] || fail 'Expected c104 2.3.0'
}
clean_network(){
  local p b n
  p=$(ps -eo pid=,comm=,args= | awk '$2 ~ /^(python([0-9.]+)?|zebra|ospfd|mgmtd)$/ && $0 ~ /launch_1s\.py|wattson\.services\.deployment|observe_retry\.py|server_stage14\.py|ready_d1\.py|live_m5\.py|capture_d1\.py|auto_arm\.py|\/tmp\/wattson_r/ {print}')
  b=$(sudo ovs-vsctl list-br)
  n=$(sudo ip netns list)
  if [[ -n "$p" || -n "$(grep -E '^s[0-9]+$' <<< "$b" || true)" || -n "$(grep -E '^w_' <<< "$n" || true)" ]]; then
    printf 'Processes:\n%s\nBridges:\n%s\nNamespaces:\n%s\n' "$p" "$b" "$n" >&2
    fail 'Existing lab resources; stop and inspect them before launching. No resources deleted.'
  fi
}
validate_run(){
  [[ -d "$RUN" && -O "$RUN" && -w "$RUN" ]] || fail "Run directory must be owned and writable by the current user: $RUN"
  [[ "$(findmnt -n -o FSTYPE -T "$RUN")" == ext4 ]] || fail 'Run directory must be on ext4'
  local f
  for f in physical.jsonl physical-latest.json physical-latest.tmp arm.json arm.tmp abort.json abort.tmp observations.jsonl.gz capture-report.json ids; do fresh "$RUN/$f"; done
  fresh "$OBS"
  for f in schedule.json scenario/extensions.yml scenario/d1_extension.py scenario/facilities.yml scenario/power-grid.yml; do file "$RUN/$f"; done
  cmp -s "$STAGE/d1_extension.py" "$RUN/scenario/d1_extension.py" || fail 'Copied extension differs from source'
  printf '%s  %s\n' "$SCHEDULE_SHA" "$RUN/schedule.json" | sha256sum -c -
  # Test user-side atomic replacement and cleanup without consuming the run.
  python3 - "$RUN" <<'PY'
import json,sys,tempfile
from pathlib import Path
with tempfile.TemporaryDirectory(prefix='.user-path-check-',dir=sys.argv[1]) as td:
    p=Path(td); t=p/'test.tmp'; q=p/'test.json'
    t.write_text('{"ok": true}'); t.replace(q)
    if json.loads(q.read_text()) != {'ok':True}: raise RuntimeError('User filesystem probe failed')
print('PASS: user write / replace / read')
PY
  # Same interpreter, cwd and explicit source environment as the actual simulator.
  sudo env PYTHONPATH="$STAGE" SHERLOCK_STAGE15_DIR="$STAGE" "$WPY" - "$RUN" "$STAGE" "$OFF" "$NATIVE" <<'PY'
import hashlib,json,sys,tempfile
from pathlib import Path
from wattson.util.misc import dynamic_load_class_from_file
import native_preflight
run,stage,off,native=map(lambda x:Path(x).resolve(),sys.argv[1:])
def require(ok,msg):
    if not ok: raise RuntimeError(msg)
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
cls=dynamic_load_class_from_file(run/'scenario/d1_extension.py','D1Extension')
g=cls.extend_post_physical.__globals__
require(g['RUN']==run,'Extension RUN mismatch')
require(g['STAGE']==stage,'Extension STAGE mismatch')
require(Path(native_preflight.__file__).resolve()==stage/'native_preflight.py','Wrong native_preflight module')
refpath=g['STAGE'].parent/'rural-stage9/reference.json'
ref=json.loads(refpath.read_text())
points={k:v for k,v in ref['points'].items() if (v['element'].startswith('bus.') and v['attribute']=='voltage') or (v['element'].split('.')[0] in ('load','sgen') and v['attribute'] in ('active_power','reactive_power'))}
spec=json.loads((run/'schedule.json').read_text())
require(len(points)==300 and set(points)==set(spec['static_values']),'Physical reference inventory mismatch')
require(len(spec['rows'])==49 and len(spec['native_states'])==49,'Schedule inventory mismatch')
require(spec['offline_report_sha256']==sha(off) and spec['native_report_sha256']==sha(native),'Screening report identity mismatch')
require(spec['source_grid_sha256']==sha(run/'scenario/power-grid.yml'),'Cloned electrical grid hash mismatch')
require(json.loads((run/'scenario/extensions.yml').read_text())==[{'class':'D1Extension','file':'d1_extension.py'}],'Unexpected scenario extension configuration')
for name in ('physical.jsonl','physical-latest.json','arm.json','abort.json'):
    require(not (run/name).exists(),'Import created execution artifact: '+name)
with tempfile.TemporaryDirectory(prefix='.root-path-check-',dir=run) as td:
    p=Path(td); g['atomic'](p/'probe.json',{'ok':True})
    require(json.loads((p/'probe.json').read_text())=={'ok':True},'Root atomic publication failed')
    g['atomic'](p/'probe.json',{'ok':False})
    require(json.loads((p/'probe.json').read_text())=={'ok':False},'Root atomic replacement failed')
print('PASS: exact cloned extension, source path, 300 references, 49 states, source grid and report hashes, root publication')
print('RUN:',run,'\nSTAGE:',stage,'\nREFERENCE:',refpath)
PY
  echo 'PASS: pre-launch directory validation; no run artifacts created'
}
require_live(){
  local count
  count=$(sudo ip netns exec w_n1 ss -Hnt state established '( dport = :2404 )' | wc -l)
  [[ "$count" -eq 60 ]] || fail "Expected 60 established IEC 104 connections; found $count"
  sudo ip netns exec w_n1 ss -Hlnpt | grep -E ':51005\b' >/dev/null || fail 'CCX publisher unavailable'
  sudo ip netns exec w_n1 ss -Hlnpt | grep -E ':51006\b' >/dev/null || fail 'CCX query endpoint unavailable'
  python3 - "$RUN/physical-latest.json" <<'PY'
import json,time,sys
from pathlib import Path
p=Path(sys.argv[1]); deadline=time.monotonic()+.5
while True:
    try: d=json.loads(p.read_text()); break
    except FileNotFoundError:
        if time.monotonic()>=deadline: raise
        time.sleep(.025)
if not (d['status']=='idle' and d['converged'] is True and 0<=time.time()-d['solver_finished_at']<=4):
    raise SystemExit('PRECHECK FAILED: physical baseline not fresh, converged and idle')
print('PASS: live physical baseline, 60 connected RTUs and both CCX endpoints')
print(json.dumps(d,indent=2))
PY
}
case "$ACTION" in
 prepare)
  paths
  sudo service openvswitch-switch start
  clean_network
  mkdir -p "$HOME/sherlock-runs" "$ARTBASE" "$HOME/sherlock-diagnostics"
  [[ "$(findmnt -n -o FSTYPE -T "$HOME/sherlock-runs")" == ext4 ]] || fail 'Experiment parent is not ext4'
  [[ "$(findmnt -n -o FSTYPE -T "$ARTBASE")" == ext4 ]] || fail 'Artifact parent is not ext4'
  fresh "$RUN"; fresh "$OBS"
  python3 "$STAGE/prepare_d1.py" --run-dir "$RUN" --offline-report "$OFF" --native-report "$NATIVE"
  validate_run
  ;;
 launch)
  paths; clean_network; validate_run
  [[ -d "$ARTBASE" ]] && sudo test -w "$ARTBASE" || fail "Missing or unwritable artifact parent: $ARTBASE"
  [[ "$(findmnt -n -o FSTYPE -T "$ARTBASE")" == ext4 ]] || fail 'Artifact parent is not ext4'
  ARTIFACTS="$ARTBASE/$NAME-$(date +%Y%m%d-%H%M%S)-$$"
  fresh "$ARTIFACTS"
  echo "Runtime artifacts: $ARTIFACTS"
  exec sudo env PYTHONPATH="$STAGE" SHERLOCK_STAGE15_DIR="$STAGE" "$WPY" "$LAB/rural-stage13/launch_1s.py" "$RUN/scenario" --artifact-directory "$ARTIFACTS" --synchronous-start
  ;;
 check)
  require_live
  sudo python3 "$LAB/rural-stage8/scada_check.py" --capture-seconds 10 --output "$RUN/scada-report.json"
  ;;
 collector)
  require_live; fresh "$OBS"
  sudo install -d -m 0755 "$OBS"
  exec sudo ip netns exec w_n1 "$WPY" "$STAGE/observe_retry.py" --seconds 0 --initialize-discrete --output-dir "$OBS"
  ;;
 viewer)
  [[ -d "$RUN" && -d "$OBS" ]] || fail 'Run/collector directory missing'
  cd "$LAB/wattson-backend-stage1"
  exec sudo "$WPY" server_stage14.py --live 03 --port 8765 --observed-file "$OBS/observed.json" --ids-dir "$IDS"
  ;;
 arm)
  [[ -d "$OBS" ]] || fail 'Start collector first'
  require_live; fresh "$IDS"
  exec python3 -u "$PKG/tools/auto_arm.py" --lab "$LAB" --run-dir "$RUN" --observed-file "$OBS/observed.json" --ids-dir "$IDS" --timeout 600
  ;;
 ids)
  [[ -d "$OBS" && -d "$RUN" && -w "$RUN" ]] || fail 'Run/collector directory missing or unwritable'
  fresh "$IDS"
  export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=4
  exec "$MLPY" "$STAGE/ready_d1.py" --observed-file "$OBS/observed.json" --ids-dir "$IDS" --timeout 240
  ;;
 evidence)
  mkdir -p "$HOME/sherlock-diagnostics"
  exec bash "$PKG/tools/collect_evidence.sh" "$RUN" "$IDS" "$OBS"
  ;;
 *) fail 'Unknown action: prepare, launch, check, collector, viewer, arm, ids or evidence';;
esac
