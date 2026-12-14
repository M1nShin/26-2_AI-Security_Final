#!/usr/bin/env bash
# Run as the normal WSL user after stopping Sherlock. Read-only export of explicit project trees.
set -euo pipefail
umask 077
fail(){ printf 'Export stopped: %s\n' "$*" >&2; exit 1; }
[[ $EUID -ne 0 ]] || fail 'Run without sudo; the script elevates only read-only inspection/archive commands.'
[[ $# -ge 1 ]] || fail 'Usage: bash tools/export_local.sh /absolute/output.tar [extra-project-path ...]'
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
LAB=$(realpath -e "${LAB:-/mnt/c/Users/User/Documents/2026/2/sherlock-lab}")
OUT=$(realpath -m -- "$1"); shift
[[ "$OUT" == *.tar && ! -e "$OUT" && ! -e "$OUT.partial" ]] || fail 'Use a new .tar output path.'
[[ -d "$(dirname "$OUT")" ]] || fail 'Output directory does not exist.'
[[ -f "$ROOT/SHA256SUMS" ]] || fail 'Extract the submission ZIP first.'
(cd "$ROOT"; sha256sum -c SHA256SUMS)
required=("$LAB" "$HOME/sherlock-m5-venv" "$HOME/simbench-venv" "$HOME/sherlock-dependencies" "$HOME/sherlock-deploy-v3.1" "$HOME/sherlock-runs" "$HOME/wattson-runtime")
optional=("$HOME/sherlock-deploy" "$HOME/sherlock-deploy-v2" "$HOME/sherlock-deploy-v3" "$HOME/sherlock-operational-eval" "$HOME/stage15-checkpoint" "$HOME/sherlock-diagnostics" "$HOME/d1_run.sh" "$HOME/d2a-live" "$HOME/d2a-package" "$HOME/d2b1-live" "$HOME/d2b1-package")
for p in "${required[@]}"; do [[ -d "$p" ]] || fail "Missing required project tree: $p"; done
for p in wattson powerowl rural-stage6 rural-stage8 rural-stage9 rural-stage11 rural-stage13 rural-stage15 wattson-backend-stage1 wattson-venv; do [[ -d "$LAB/$p" ]] || fail "Missing lab directory: $p"; done
for p in rural-stage13/launch_1s.py rural-stage13/live_m5.py rural-stage11/run_recorded.py rural-stage15/prepare_d1.py rural-stage15/observe_retry.py rural-stage15/ready_d1.py rural-stage15/d1_extension.py rural-stage15/native_preflight.py rural-stage15/preflight02/preflight-report.json rural-stage15/native-preflight01/native-preflight-report.json rural-stage8/scada_check.py rural-stage9/reference.json wattson-backend-stage1/server_stage14.py wattson-backend-stage1/ids_bridge.py wattson-backend-stage1/powerowl-grid-viewer-stage14.html; do [[ -f "$LAB/$p" ]] || fail "Missing runtime prerequisite: $p"; done
printf '%s  %s\n' 'f045ef1c501424e8c2fbf0b5839b9f05e32d8776eabbb3959755d11ca231b7fb' "$LAB/rural-stage11/model/models/M5-F11.pkl" '248fda7c9484e7ca376e30c3a2b0883a700b6be74cb4a66770b3b6350e9771dc' "$LAB/03-Rural/test.n402.state.gz" | sha256sum -c -
[[ "$("$LAB/wattson-venv/bin/python3" -I -c 'from importlib.metadata import version; print(version("c104"))')" == 2.3.0 ]] || fail 'Unexpected c104 version.'
paths=("${required[@]}"); missing=()
for p in "${optional[@]}"; do if [[ -e "$p" ]]; then paths+=("$p"); else missing+=("$p"); fi; done
for p in "$@"; do [[ "$p" == /* && -e "$p" ]] || fail "Extra path must exist and be absolute: $p"; paths+=("$(realpath -e -- "$p")"); done
for p in "${paths[@]}"; do
  [[ "$p" != / && "$p" != "$HOME" && "$p" != /mnt && "$p" != /mnt/c && "$p" != /home && "$p" != /root ]] || fail "Refusing an overly broad tree: $p"
  case "$OUT/" in "$p/"*) fail "Output is inside archived tree: $p";; esac
  case "$ROOT/" in "$p/"*) fail "Extract submission outside archived trees: $p";; esac
  case "$HOME/" in "$p/"*) fail "Staging home is inside archived tree: $p";; esac
done
sudo -v
# Refuse an active simulator/controller rather than interrupting it.
sudo python3 - "$LAB" <<'PY'
import pathlib,sys,os,re
lab=sys.argv[1]; names={'launch_1s.py','observe_retry.py','live_m5.py','continuous_ids.py','audit_server.py','server_stage14.py','capture_d1.py','auto_arm.py','ready_d1.py'}; active=[]
for p in pathlib.Path('/proc').glob('[0-9]*/cmdline'):
    try: a=p.read_bytes().decode(errors='replace').strip('\0').split('\0')
    except OSError: continue
    if not a or not re.fullmatch(r'python(?:[0-9.]+)?',os.path.basename(a[0])): continue
    if any(os.path.basename(x) in names or 'wattson.services.deployment' in x or ('sherlock-deploy' in x and x.endswith('/deploy.py')) for x in a[1:]): active.append((p.parent.name,a[:4]))
if active: print('Active Sherlock processes:',active); sys.exit(1)
PY
ns=$(sudo ip netns list); if grep -Eq '^w_(n[0-9]+|wattson)( |$)' <<< "$ns"; then fail 'Lab network namespaces remain. Complete normal shutdown first.'; fi
STAGE=$(mktemp -d "$HOME/.sherlock-submission.XXXXXXXX")
trap 'rc=$?; if [[ $rc -ne 0 ]]; then printf "Export failed. Staging retained: %s\n" "$STAGE" >&2; fi' EXIT
mkdir -p "$STAGE/environment" "$STAGE/submission"
cp -a "$ROOT/." "$STAGE/submission/"
printf '%s\n' "${paths[@]}" > "$STAGE/environment/paths.txt"
printf '%s\n' "${missing[@]}" > "$STAGE/environment/missing-optional-paths.txt"
{ uname -a; cat /etc/os-release; } > "$STAGE/environment/system.txt"
dpkg-query -W -f='${Package}\t${Version}\n' > "$STAGE/environment/debian-packages.tsv"
for pair in "wattson:$LAB/wattson-venv" "ml:$HOME/sherlock-m5-venv" "simbench:$HOME/simbench-venv"; do
  name=${pair%%:*}; v=${pair#*:}
  "$v/bin/python" -V > "$STAGE/environment/$name-python.txt" 2>&1
  "$v/bin/python" -m pip freeze --all > "$STAGE/environment/$name-freeze.txt"
  if "$v/bin/python" -m pip check > "$STAGE/environment/$name-pip-check.txt" 2>&1; then echo 0; else echo 1; fi > "$STAGE/environment/$name-pip-check-exit.txt"
done
for pair in "wattson:$LAB/wattson" "powerowl:$LAB/powerowl" "c104:$HOME/sherlock-dependencies/iec104-python"; do
  name=${pair%%:*}; p=${pair#*:}
  if git -C "$p" rev-parse HEAD > "$STAGE/environment/$name-commit.txt" 2>/dev/null; then
    git -C "$p" status --short > "$STAGE/environment/$name-status.txt"
    git -C "$p" submodule status --recursive > "$STAGE/environment/$name-submodules.txt"
  else printf 'Git revision unavailable\n' > "$STAGE/environment/$name-commit.txt"; fi
done
# Keep original paths relative to /, without following symlinks or collecting Git internals.
rel=(); for p in "${paths[@]}"; do rel+=("${p#/}"); done
sudo du -sh -- "${paths[@]}"; df -h "$STAGE" "$(dirname "$OUT")"
printf 'Creating runtime archive.\n'
sudo tar --exclude='*/.git' -czf "$STAGE/runtime-local.tar.gz.partial" -C / -- "${rel[@]}"
sudo chown "$(id -u):$(id -g)" "$STAGE/runtime-local.tar.gz.partial"
mv "$STAGE/runtime-local.tar.gz.partial" "$STAGE/runtime-local.tar.gz"
gzip -t "$STAGE/runtime-local.tar.gz"
tar -tzf "$STAGE/runtime-local.tar.gz" > "$STAGE/runtime-members.txt"
(cd "$STAGE"; find . -type f ! -path './SHA256SUMS' -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS; sha256sum -c SHA256SUMS)
tar -cf "$OUT.partial" -C "$STAGE" .
tar -tf "$OUT.partial" > /dev/null
# Verify the written archive's runtime payload, not just the staging copy.
expected=$(sha256sum "$STAGE/runtime-local.tar.gz" | cut -d' ' -f1)
actual=$(tar -xOf "$OUT.partial" ./runtime-local.tar.gz | sha256sum | cut -d' ' -f1)
[[ "$expected" == "$actual" ]] || fail 'Final runtime payload checksum mismatch.'
mv "$OUT.partial" "$OUT"
sha256sum "$OUT" > "$OUT.sha256"
printf '\nExport complete: %s\nReview contents before submission. Staging retained at: %s\n' "$OUT" "$STAGE"
