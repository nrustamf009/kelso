#!/usr/bin/env bash
# End-to-end smoke test without models or Google access:
# fake ASR (sidecar words) + DEMO LLM + dry-run Google Drive. Prints what would be created in Drive.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export HUB_DATA_DIR="$TMP/data" ASR_ENGINE=fake LLM_BACKEND=fake STORAGE_BACKEND=dry_run DIARIZATION=auto
cp "$ROOT/hub/tests/fixtures/talk_two_voices.m4a" "$TMP/2027-03-12_0905_roomA.m4a"
cp "$ROOT/hub/tests/fixtures/talk_two_voices.asr.json" "$TMP/2027-03-12_0905_roomA.asr.json"
cp "$ROOT/hub/tests/fixtures/talk_two_voices.diar.json" "$TMP/2027-03-12_0905_roomA.diar.json"
cd "$ROOT/hub"
uv run pmi-transcribe run "$TMP/2027-03-12_0905_roomA.m4a" --room A --out "$TMP/out"
echo "--- Drive operations (dry run) ---"
python3 - "$HUB_DATA_DIR/dry_run_drive.log.jsonl" <<'EOF'
import json, sys
for line in open(sys.argv[1]):
    e = json.loads(line)
    if e["op"] == "create":
        print(f"create {e['mimeType']:<42} {e['name']}")
    else:
        print(e["op"], e.get("id", ""))
EOF
echo "--- Transcript (first lines) ---"
sed -n '1,14p' "$TMP/out/session-1.md"
echo "SMOKE OK"
