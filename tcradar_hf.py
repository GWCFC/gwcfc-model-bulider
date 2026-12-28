#!/usr/bin/env python3
"""The Hurricane Hunters' airborne radar (TC-RADAR, 1997 to 2024), drawn here once and kept on Hugging Face.

The parsing server used to hold these pictures and hand them out (/tcradar/index, /places, /png). It is a fixed
archive, so it is drawn once: the storm list and every swath at the heights forecasters look at, then the whole
folder goes to the dataset (tcradar/ in gwcfc/gwcfc-models-3), where the page reads it (Dec 15, 2026: nothing on the
server any more). Run again by hand, it draws only what is missing and sends only what is new.

    python3 tcradar_hf.py --budget 9000

Dec 18, 2026: the first daily runs saved nothing. The drawing clock starts only after the 1.5 GB download, and
4.7 hours of drawing plus the download plus sending some 30,000 pictures did not fit in the job's 350 minutes, so
GitHub stopped each run before the send and every picture was lost. Now each run draws for 2.5 hours, sends what it
drew, and the job runs every 8 hours: the archive fills in over a few runs and nothing drawn is thrown away.
"""
import argparse
import os
import subprocess
import sys

import build as B

REPO = os.environ.get("GWCFC_HF_PIC_REPO") or "gwcfc/gwcfc-models-3"


def note(api, msg):
    """A one-line status file beside the pictures (tcradar/status.txt), so how far a run got can be seen from outside,
    without the job's logs (Dec 19, 2026: two runs left nothing at all and no clue why)."""
    import time
    print(msg, flush=True)
    try:
        api.upload_file(path_or_fileobj=(time.strftime("%Y-%m-%d %H:%M UTC ", time.gmtime()) + msg + "\n").encode(),
                        path_in_repo="tcradar/status.txt", repo_id=REPO, repo_type="dataset",
                        commit_message="TC-RADAR: " + msg[:60])
    except Exception as e:                              # noqa: BLE001
        print("status not sent:", e, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=float, default=5400)
    a = ap.parse_args()
    if not B.unlock_pipeline():
        print("could not unlock the pipeline", flush=True)
        return 1
    code = next(p for p in sys.path if os.path.exists(os.path.join(p, "tcradar_pipeline.py")))
    out = os.path.expanduser("~/wxdata/tcradar")
    os.makedirs(out, exist_ok=True)
    from huggingface_hub import HfApi, snapshot_download
    api = HfApi(token=os.environ["HF_TOKEN"].strip())
    # What is already there, so a second run carries on instead of starting over.
    try:
        snapshot_download(REPO, repo_type="dataset", allow_patterns=["tcradar/*"], local_dir=os.path.dirname(out),
                          token=os.environ["HF_TOKEN"].strip())
    except Exception as e:                              # noqa: BLE001
        print("nothing there yet:", e.__class__.__name__, flush=True)
    env = dict(os.environ, TCRADAR_DIR=out, PYTHONPATH=code)
    note(api, "started, downloading the archive")
    # The 1.5 GB archive in one go, before anything reads it (Dec 21, 2026: a run said "started" and nothing more.
    # Reading the storm list from Zenodo piece by piece, thousands of small requests, seems to hang from GitHub's
    # machines, so the whole file comes first, with retries and a time limit, and everything after reads it from disk).
    src = os.path.join(out, "src")
    os.makedirs(src, exist_ok=True)
    url = "https://zenodo.org/records/17674507/files/tc_radar_v3m_corrected_ref.nc?download=1"
    part = os.path.join(src, "tc_radar_v3m_corrected_ref.nc.part")
    dl = subprocess.run(["curl", "-sSfL", "--retry", "8", "--retry-delay", "20", "--retry-all-errors", "-C", "-",
                         "--speed-limit", "50000", "--speed-time", "120", "--max-time", "5400",
                         "-A", "GWCFCRadar/1.0 (Guta Weather and Climate Forecasting Center)", "-o", part, url],
                        capture_output=True, text=True)
    if dl.returncode != 0 or os.path.getsize(part) < 1_000_000_000:
        note(api, "download failed (curl %d): %s" % (dl.returncode, dl.stderr.strip()[-300:]))
        return 1
    os.replace(part, os.path.join(src, "tc_radar_v3m_corrected_ref.nc"))
    note(api, "archive downloaded (%.2f GB)" % (os.path.getsize(os.path.join(src, "tc_radar_v3m_corrected_ref.nc")) / 1e9))
    # The storm list first, sent at once: the page can list the storms even before a picture is drawn.
    # At most 15 minutes (it takes seconds from the downloaded file): a hang here is noted, not silent (Dec 22, 2026).
    try:
        r = subprocess.run([sys.executable, os.path.join(code, "tcradar_pipeline.py"), "--index"], cwd=code, env=env,
                           capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired as e:
        note(api, "storm list hung for 15 minutes: " + ((e.stderr or b"")[-300:].decode("utf-8", "replace") if isinstance(e.stderr, bytes) else str(e.stderr or "")[-300:]))
        return 1
    print(r.stdout[-3000:], r.stderr[-3000:], flush=True)
    note(api, "storm list built (exit %d)" % r.returncode)
    if r.returncode != 0 or not os.path.exists(os.path.join(out, "index.json")):
        note(api, "storm list failed: " + (r.stderr.strip().splitlines() or ["no output"])[-1][:300])
        return 1
    # Any failure here is noted too (Dec 21, 2026: a run stopped silently right after the download).
    try:
        api.upload_file(path_or_fileobj=os.path.join(out, "index.json"), path_in_repo="tcradar/index.json",
                        repo_id=REPO, repo_type="dataset", commit_message="TC-RADAR storm list")
        note(api, "storm list sent, drawing")
    except Exception as e:                              # noqa: BLE001
        note(api, "storm list not sent (%s %s), drawing anyway" % (e.__class__.__name__, str(e)[:200]))
    r = subprocess.run([sys.executable, os.path.join(code, "tcradar_pipeline.py"), "--bake", "--resume",
                        "--budget", str(a.budget)], cwd=code, env=env, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        note(api, "drawing stopped: " + (r.stderr.strip().splitlines() or ["no output"])[-1][:300])
    print("drawn, sending", flush=True)
    # The mirror of the source file is not sent, only the storm list, the places and the pictures.
    # Sent in batches of 400 pictures, each its own commit, with the count on the status line (Dec 27, 2026: one big
    # send of every picture at the end did not finish inside the job's time, so a stopped run kept nothing). Pictures
    # already on Hugging Face are skipped, so each run carries on where the last one stopped.
    from huggingface_hub import CommitOperationAdd
    try:
        have = set(api.list_repo_files(REPO, repo_type="dataset"))
    except Exception:                                   # noqa: BLE001
        have = set()
    todo = []
    for root, _, files in os.walk(os.path.join(out, "png")):
        for f in sorted(files):
            if not f.endswith(".png"):
                continue
            full = os.path.join(root, f)
            rel = "tcradar/" + os.path.relpath(full, out).replace(os.sep, "/")
            if rel not in have:
                todo.append((rel, full))
    for extra in ("places.json",):
        if os.path.exists(os.path.join(out, extra)):
            todo.append(("tcradar/" + extra, os.path.join(out, extra)))
    # Big batches, few commits (Dec 28, 2026): the dataset allows 128 commits an hour for everything sent to it, and
    # the satellite builders use most of them, so 400-picture batches with a status note every five ran into "429 Too
    # Many Requests" after the first batch. Now 5,000 pictures a commit (about 50 MB), no notes in between, and a 429
    # waits ten minutes and tries the same batch again (up to six times) instead of giving up.
    import time
    BATCH = 5000
    sent = 0
    for k in range(0, len(todo), BATCH):
        part = todo[k:k + BATCH]
        for tries in range(7):
            try:
                api.create_commit(REPO, repo_type="dataset", commit_message="TC-RADAR pictures %d to %d" % (k + 1, k + len(part)),
                                  operations=[CommitOperationAdd(path_in_repo=r, path_or_fileobj=f) for r, f in part])
                sent += len(part)
                print("sent %d of %d" % (sent, len(todo)), flush=True)
                break
            except Exception as e:                      # noqa: BLE001
                if "429" in str(e) and tries < 6:
                    print("rate limited, waiting 10 minutes", flush=True)
                    time.sleep(600)
                    continue
                note(api, "send failed after %d of %d: %s %s" % (sent, len(todo), e.__class__.__name__, str(e)[:200]))
                return 1
    n = sent
    note(api, "sent, %d new pictures this run" % n)
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
