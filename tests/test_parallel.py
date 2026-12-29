#!/usr/bin/env python3
"""Concurrency probe: N parallel HTTPS fetches through the tunnel SOCKS
port. Distinguishes 'single-connection OK, flood fails' (playit/agent/
relay connection bottleneck) from a general tunnel failure."""
import concurrent.futures
import subprocess
import sys

import os
N = int(os.environ.get("PARALLEL_N", "120"))


def fetch(i):
    r = subprocess.run(
        ["curl.exe", "-s", "--max-time", "25", "--socks5-hostname",
         "127.0.0.1:10808", "https://api.ipify.org"],
        capture_output=True, text=True, timeout=30)
    return r.returncode == 0 and bool(r.stdout.strip())


with concurrent.futures.ThreadPoolExecutor(max_workers=N) as ex:
    results = list(ex.map(fetch, range(N)))
print(f"parallel fetches OK: {sum(results)}/{N}")
print("VERDICT:", "CONCURRENCY WALL" if sum(results) < N // 2 else
      "parallel OK - flood is not the problem")
