#!/usr/bin/env bash
# Model registry operations against s3://$MODEL_BUCKET/registry/ (layout in tinyllm/registry.py).
#
#   scripts/registry.sh publish <version> <model-dir> <eval-report> <image-ref> [run-url]
#       register the version and promote it to champion (CI publish job, after signing passed)
#   scripts/registry.sh rollback [reason]
#       point champion back at the version it replaced
#   scripts/registry.sh status
#       show the champion and its history
#
# models/latest/ always holds the champion's files: the pull-request gates read their baseline
# there through a read-only role, so promotion and rollback both copy the champion to it.
# Needs python3 (standard library only) and the aws CLI with write access to the bucket.
set -euo pipefail
: "${MODEL_BUCKET:?set MODEL_BUCKET}"
S3="s3://$MODEL_BUCKET/registry"
STORE="$(mktemp -d)"
trap 'rm -rf "$STORE"' EXIT
reg() { python3 -m tinyllm.registry "$@" --store "$STORE"; }

fetch_alias() {
  mkdir -p "$STORE/aliases"
  aws s3 cp --only-show-errors "$S3/aliases/champion.json" "$STORE/aliases/champion.json" 2>/dev/null \
    || echo "no champion yet"
}
fetch_card() {  # promote and rollback check that the target version is registered
  aws s3 cp --only-show-errors "$S3/versions/$1/model_card.json" "$STORE/versions/$1/model_card.json"
}
materialize() {  # copy the champion's files to models/latest/
  aws s3 sync --only-show-errors --delete "$S3/versions/$1/model/" "s3://$MODEL_BUCKET/models/latest/"
  echo "champion is now $1 (copied to models/latest/)"
}

case "${1:-}" in
  publish)
    version="$2" model_dir="$3" eval_report="$4" image="$5" run_url="${6:-}"
    fetch_alias
    # Versions are immutable in S3, not just in this temporary copy: a re-run never overwrites one.
    if aws s3 cp --only-show-errors "$S3/versions/$version/model_card.json" "$STORE/existing.json" 2>/dev/null; then
      champion=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$STORE/aliases/champion.json" 2>/dev/null || true)
      [ "$champion" = "$version" ] && { echo "version $version is already registered and champion; nothing to do"; exit 0; }
      echo "version $version is already registered but is not champion; promote or roll back explicitly" >&2
      exit 1
    fi
    reg register --version "$version" --model-dir "$model_dir" --eval-report "$eval_report" \
      --image "$image" ${run_url:+--run-url "$run_url"} > /dev/null
    reg promote --version "$version" --reason "passed every CI gate and signature verification${run_url:+ ($run_url)}" > /dev/null
    # Version first, alias last: a reader never sees an alias pointing at a half-uploaded version.
    aws s3 cp --only-show-errors --recursive "$STORE/versions/$version/" "$S3/versions/$version/"
    aws s3 cp --only-show-errors "$STORE/aliases/champion.json" "$S3/aliases/champion.json"
    materialize "$version"
    ;;
  rollback)
    fetch_alias
    previous=$(python3 -c 'import json,sys; h=json.load(open(sys.argv[1]))["history"]; print(h[0]["version"] if h else "")' \
      "$STORE/aliases/champion.json" 2>/dev/null || true)
    [ -n "$previous" ] || { echo "champion has no earlier version to roll back to" >&2; exit 1; }
    fetch_card "$previous"
    reg rollback --reason "${2:-manual rollback}" > /dev/null
    aws s3 cp --only-show-errors "$STORE/aliases/champion.json" "$S3/aliases/champion.json"
    materialize "$previous"
    ;;
  status)
    fetch_alias
    [ -f "$STORE/aliases/champion.json" ] && cat "$STORE/aliases/champion.json"
    ;;
  *)
    sed -n '2,12p' "$0"
    exit 2
    ;;
esac
