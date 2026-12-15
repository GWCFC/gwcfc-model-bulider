#!/usr/bin/env python3
"""ASCAT passes kept on Hugging Face, so the Time Machine can show ASCAT winds for any hour from now on (Dec 16, 2026).

Triple-A Tropics publishes the last 60 hours of EUMETSAT's ASCAT passes. The parsing server used to keep every pass it
saw (pi/ascat_global.py collect); it is cut off, so this does the same here: every pass not kept yet, thinned to one
wind per half degree exactly as collect did (thin_pass), goes to gwcfc/gwcfc-models-3 under ascat/arc/YYYYMMDD/, with
that day's index.json listing them. The page reads a day's index and merges the passes of the 12 hours before a moment.

    python3 ascat_hf.py
"""
import json
import math
import os
import sys

import requests
from huggingface_hub import CommitOperationAdd, HfApi

AAA = "https://cdn.triple-a-tropics.com/ascat"
REPO = os.environ.get("GWCFC_HF_PIC_REPO") or "gwcfc/gwcfc-models-3"
HF = f"https://huggingface.co/datasets/{REPO}/resolve/main"
THIN_DEG = 0.5


def thin_pass(d):
    w = d.get("wvc") or {}
    la, lo, kt, di = w.get("la") or [], w.get("lo") or [], w.get("kt") or [], w.get("dir") or []
    cells = {}
    for i in range(min(len(la), len(lo), len(kt), len(di))):
        a, o, k, r = la[i], lo[i], kt[i], di[i]
        if a is None or o is None or k is None or r is None:
            continue
        o = ((o + 180.0) % 360.0) - 180.0
        key = (int(math.floor((a + 90) / THIN_DEG)), int(math.floor((o + 180) / THIN_DEG)))
        rad = math.radians(r)
        u, v = -k * math.sin(rad), -k * math.cos(rad)
        c = cells.get(key)
        if c:
            c[0] += a; c[1] += o; c[2] += u; c[3] += v; c[4] += 1
        else:
            cells[key] = [a, o, u, v, 1]
    rows = []
    for a, o, u, v, n in cells.values():
        u, v = u / n, v / n
        rows.append([round(a / n, 2), round(o / n, 2), round(math.hypot(u, v), 1),
                     int(round(math.degrees(math.atan2(-u, -v)))) % 360])
    return rows


def main():
    s = requests.Session()
    s.headers["User-Agent"] = "GWCFC builder (ascat archive)"
    man = s.get(f"{AAA}/manifest.json", timeout=60).json()
    by_day = {}
    for p in man.get("passes") or []:
        if p.get("id") and p.get("file") and p.get("mid_utc"):
            by_day.setdefault(p["mid_utc"][:10].replace("-", ""), []).append(p)
    api = HfApi(token=os.environ["HF_TOKEN"].strip())
    ops, added = [], 0
    for day, ps in sorted(by_day.items()):
        r = s.get(f"{HF}/ascat/arc/{day}/index.json", timeout=60)
        idx = r.json() if r.ok else {"day": day, "passes": []}
        have = {x["id"] for x in idx["passes"]}
        new = [p for p in ps if p["id"] not in have]
        for p in new:
            try:
                d = s.get(f"{AAA}/{p['file']}", timeout=120).json()
            except Exception as e:                       # noqa: BLE001
                print(f"{p['id']}: {e}", flush=True)
                continue
            body = json.dumps({"id": p["id"], "sensor": d.get("sensor") or p.get("sensor"), "mid_utc": p["mid_utc"],
                               "rows": thin_pass(d)}, separators=(",", ":")).encode()
            ops.append(CommitOperationAdd(path_in_repo=f"ascat/arc/{day}/{p['id']}.json", path_or_fileobj=body))
            idx["passes"].append({"id": p["id"], "sensor": d.get("sensor") or p.get("sensor"), "mid_utc": p["mid_utc"]})
            added += 1
        if new:
            idx["passes"].sort(key=lambda x: x["mid_utc"])
            ops.append(CommitOperationAdd(path_in_repo=f"ascat/arc/{day}/index.json",
                                          path_or_fileobj=json.dumps(idx, separators=(",", ":")).encode()))
    if ops:
        api.create_commit(REPO, repo_type="dataset", operations=ops, commit_message=f"ascat: {added} passes kept")
    print(f"ascat: {added} new passes kept", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
