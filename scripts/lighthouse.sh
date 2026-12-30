#!/bin/sh
# Lighthouse (mobile, default throttling) on a URL; prints category scores and failing audits.
# usage: LH=path/to/lighthouse scripts/lighthouse.sh URL [out.json]
set -e
URL=$1; OUT=${2:-/tmp/lh.json}; LH=${LH:-npx -y lighthouse@12}
PROFILE=$(mktemp -d)
CHROME_PATH=${CHROME_PATH:-/usr/bin/chromium} $LH "$URL" --quiet --chrome-flags="--headless=new --no-sandbox --user-data-dir=$PROFILE" \
  --only-categories=performance,accessibility,best-practices,seo --output=json --output-path="$OUT" >/dev/null 2>&1 || true
rm -rf "$PROFILE"
python3 - "$OUT" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
print({k: round(v["score"] * 100) for k, v in d["categories"].items()})
for k, v in d["categories"].items():
    for r in v["auditRefs"]:
        a = d["audits"][r["id"]]
        if a["score"] is not None and a["score"] < 0.9 and r["weight"] > 0:
            print(" ", k, r["id"], a["score"], a.get("displayValue", ""))
PY
