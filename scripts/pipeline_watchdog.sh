#!/usr/bin/env bash
# Keep the two long-running halves of the prenatal-US pipeline alive:
#   1) bdpan_sync.py  — dedupe-aware upload of new PDFs to Baidu Netdisk
#   2) pubmed_dl run  — retry downloads, rotating publisher groups so the
#      same failures are not hammered on every restart.
set -u
cd "$(dirname "$0")/.." || exit 1
LOG="downloads/logs/watchdog.log"
GROUP_FILE="downloads/.watchdog_group"
mkdir -p downloads/logs
export PUBMED_DL_WALL_WAIT=120 PUBMED_DL_ROUNDS=3 \
       PUBMED_DL_ACT_DELAY=20 PUBMED_DL_WALL_BACKOFF=60

GROUPS=(
  "10.1136,10.1093,10.1159,10.1001,10.1056,10.1080"
  "10.1177,10.1148,10.1002,10.1111,10.1038,10.1515"
  "10.1089,10.1097,10.1067,10.1007,10.1186,10.3389"
)

log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }

while true; do
  now=$(date +%s)
  if pgrep -f "scripts/bdpan_sync.py" >/dev/null; then
    mtime=$(stat -c %Y downloads/logs/bdpan_sync.log 2>/dev/null || echo 0)
    if [ $((now - mtime)) -gt 1200 ]; then
      log "bdpan_sync log stale $((now - mtime))s; restarting"
      pkill -f "scripts/bdpan_sync.py"
      sleep 3
    fi
  fi
  if ! pgrep -f "scripts/bdpan_sync.py" >/dev/null; then
    log "restarting bdpan_sync"
    setsid nohup .venv/bin/python scripts/bdpan_sync.py --workers 8 --sleep 300 \
      >> downloads/logs/bdpan_sync.log 2>&1 &
  fi
  if pgrep -f "pubmed_dl run --csv data/pubmed_search_plus_zip.csv" >/dev/null; then
    mtime=$(stat -c %Y downloads/state.jsonl 2>/dev/null || echo 0)
    if [ $((now - mtime)) -gt 2400 ]; then
      log "pubmed_dl state stale $((now - mtime))s; restarting"
      pkill -f "pubmed_dl run"
      sleep 3
    fi
  fi
  if ! pgrep -f "pubmed_dl run --csv data/pubmed_search_plus_zip.csv" >/dev/null; then
    idx=0
    [ -f "$GROUP_FILE" ] && idx=$(cat "$GROUP_FILE" 2>/dev/null || echo 0)
    idx=$(( idx % ${#GROUPS[@]} ))
    next=$(( (idx + 1) % ${#GROUPS[@]} ))
    echo "$next" > "$GROUP_FILE"
    log "restarting pubmed_dl group=$idx prefixes=${GROUPS[$idx]}"
    setsid nohup .venv/bin/python -m pubmed_dl run \
      --csv data/pubmed_search_plus_zip.csv --out downloads \
      --prefix "${GROUPS[$idx]}" --retry-failed --attempt-walled --shard 0/1 \
      >> downloads/logs/dl_merged.log 2>&1 &
  fi
  sleep 300
done
