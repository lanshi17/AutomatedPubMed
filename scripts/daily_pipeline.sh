#!/usr/bin/env bash
# Daily PubMed retrieval -> CSV -> PDF download, run by pubmed-dl-daily.timer.
#
#   1. search every query under --query-root and export the union as CSV
#   2. diff against the rolling corpus (data/corpus_rolling.csv)
#   3. hold 10.1016 records (ScienceDirect needs a human-cleared session)
#   4. download the rest with N parallel workers, each with a hard timeout and
#      an automatic retry, all in this unit's cgroup so systemd can supervise
#   5. fold today's export into the rolling corpus
#
# Everything is resumable: state lives in downloads/state*.jsonl, so a killed
# run continues where it stopped on the next invocation.
set -uo pipefail

cd "$(dirname "$0")/.." || exit 1

DAY=$(date +%Y%m%d)
SHARDS=${DAILY_SHARDS:-6}
PORT=${DAILY_PORT:-9330}
ROOT=${DAILY_QUERY_ROOT:-zip_src/fetal_us_genetic_20261026}
CORPUS=${DAILY_CORPUS:-data/corpus_rolling.csv}
SEED_CORPUS=${DAILY_SEED_CORPUS:-data/pubmed_search_plus_zip.csv}
OUT=${DAILY_OUT:-downloads}
LOGDIR="$OUT/logs/daily-$DAY"
MAX_TRIES=${DAILY_MAX_TRIES:-4}
HARD_TIMEOUT=${DAILY_HARD_TIMEOUT:-5400}

mkdir -p "$LOGDIR"

# One run at a time (the timer also refuses to start an active unit).
exec 9>"$OUT/logs/daily.lock"
if ! flock -n 9; then
    echo "another daily run holds the lock; exiting"
    exit 0
fi

export PUBMED_DL_PROFILE_BASE="${PUBMED_DL_PROFILE_BASE:-$HOME/.cache/pubmed_dl_chrome}"
export PUBMED_DL_WALL_WAIT="${PUBMED_DL_WALL_WAIT:-30}"
export PUBMED_DL_ROUNDS="${PUBMED_DL_ROUNDS:-1}"
export PUBMED_DL_WALL_BACKOFF="${PUBMED_DL_WALL_BACKOFF:-10}"
export PUBMED_DL_ACT_DELAY="${PUBMED_DL_ACT_DELAY:-5}"

PY=.venv/bin/python
[ -x "$PY" ] || PY=python3

if [ ! -f "$CORPUS" ] && [ -f "$SEED_CORPUS" ]; then
    echo "seeding $CORPUS from $SEED_CORPUS"
    cp "$SEED_CORPUS" "$CORPUS"
fi

EXPORT="data/pubmed_search_$DAY.csv"
QUEUE="data/search_new_$DAY.csv"
ELSEVIER="data/search_new_elsevier_$DAY.csv"

echo "== $(date '+%F %T') search =="
"$PY" -u -m pubmed_dl pipeline \
    --query-root "$ROOT" \
    --corpus "$CORPUS" \
    --only-new \
    --corpus-update "$CORPUS" \
    --out "$OUT" \
    --out-csv "$EXPORT" \
    --new-csv "$QUEUE" \
    --elsevier-csv "$ELSEVIER" \
    --shards "$SHARDS" --port "$PORT" \
    --no-launch
rc=$?
if [ $rc -ne 0 ]; then
    echo "search stage failed (rc=$rc)"
    exit $rc
fi
if [ ! -s "$QUEUE" ] || [ "$(wc -l < "$QUEUE")" -le 1 ]; then
    echo "no new records to download"
    exit 0
fi

echo "== $(date '+%F %T') download =="
run_shard() {
    local i=$1 log="$LOGDIR/shard$1.log" attempt rc
    for attempt in $(seq 1 "$MAX_TRIES"); do
        timeout "$HARD_TIMEOUT" "$PY" -u -m pubmed_dl run \
            --csv "$QUEUE" --out "$OUT" --shard "$i/$SHARDS" \
            --port "$((PORT + i))" --oa-first >> "$log" 2>&1
        rc=$?
        echo "== try $attempt exit=$rc $(date '+%F %T')" >> "$log"
        [ $rc -eq 0 ] && return 0
        sleep 15
    done
    return 1
}

pids=()
for i in $(seq 0 $((SHARDS - 1))); do
    run_shard "$i" &
    pids+=($!)
done
failed=0
for p in "${pids[@]}"; do
    wait "$p" || failed=1
done

# Held Elsevier records stay in a persistent queue: they are in the corpus now,
# so a later run would not offer them again.
ELSEVIER_PENDING=data/elsevier_pending.csv
if [ -s "$ELSEVIER" ] && [ "$(wc -l < "$ELSEVIER")" -gt 1 ]; then
    "$PY" -m pubmed_dl corpus-merge --into "$ELSEVIER_PENDING" --from "$ELSEVIER"
fi

echo "== $(date '+%F %T') done (failed shards: $failed) =="
"$PY" -m pubmed_dl report --out "$OUT" >/dev/null 2>&1 || true
if [ -s "$ELSEVIER" ] && [ "$(wc -l < "$ELSEVIER")" -gt 1 ]; then
    echo "Elsevier tail held in $ELSEVIER (needs a cleared ScienceDirect session)"
fi
exit $failed
