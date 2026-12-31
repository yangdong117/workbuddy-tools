import concurrent.futures
import hashlib
import os
import sys
import time
import urllib.request

URL = "https://download.codebuddy.ai/workbuddy/saas/win32-x64-user/WorkBuddy-win32-x64-user-5.13.4.47406245-82cc282b.exe"
OUT = r"G:\gpt6.3\WorkBuddy-win32-x64-user-5.13.4.47406245-82cc282b.exe"
TOTAL = 515216928
EXPECT_SHA256 = "b4deae9d93027757ebb349c4aad7849b06cab8f8e78ccaa6bd02509cc23fac7e"
PARTS = 16
CHUNK = 1024 * 256

os.makedirs(os.path.dirname(OUT), exist_ok=True)
with open(OUT, "wb") as f:
    f.truncate(TOTAL)

step = (TOTAL + PARTS - 1) // PARTS
ranges = [(i * step, min((i + 1) * step, TOTAL) - 1) for i in range(PARTS)]
ranges = [(a, b) for a, b in ranges if a <= b]

done_bytes = [0] * len(ranges)
lock = __import__("threading").Lock()
start_time = time.time()


def fetch(idx, start, end):
    expected = end - start + 1
    for attempt in range(6):
        try:
            req = urllib.request.Request(
                URL,
                headers={
                    "Range": "bytes=%d-%d" % (start, end),
                    "User-Agent": "Mozilla/5.0",
                    "Connection": "close",
                },
            )
            with urllib.request.urlopen(req, timeout=90) as resp:
                if resp.status != 206:
                    raise RuntimeError("unexpected status %s" % resp.status)
                with open(OUT, "r+b") as f:
                    f.seek(start)
                    got = 0
                    while True:
                        buf = resp.read(CHUNK)
                        if not buf:
                            break
                        f.write(buf)
                        got += len(buf)
                        with lock:
                            done_bytes[idx] = got
                    if got != expected:
                        raise RuntimeError("short part %d: %d/%d" % (idx, got, expected))
            return
        except Exception as e:
            print("part %d attempt %d failed: %s" % (idx, attempt + 1, e), flush=True)
            time.sleep(1)
    raise RuntimeError("part %d failed permanently" % idx)


with concurrent.futures.ThreadPoolExecutor(max_workers=PARTS) as ex:
    futures = {ex.submit(fetch, i, a, b): i for i, (a, b) in enumerate(ranges)}
    for fut in concurrent.futures.as_completed(futures):
        fut.result()
        total_done = sum(done_bytes)
        print("progress: %.1f%% (%d/%d bytes, %.0f s)" % (
            total_done * 100.0 / TOTAL, total_done, TOTAL, time.time() - start_time
        ), flush=True)

h = hashlib.sha256()
with open(OUT, "rb") as f:
    while True:
        buf = f.read(1024 * 1024)
        if not buf:
            break
        h.update(buf)
digest = h.hexdigest()
print("SHA256:", digest, flush=True)
print("MATCH:", digest.lower() == EXPECT_SHA256.lower(), flush=True)
if digest.lower() != EXPECT_SHA256.lower():
    sys.exit(2)
