"""Local synthetic HTTP smoke benchmark, not a production workload."""
import json
import math
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.request import ProxyHandler, build_opener


URL = "http://127.0.0.1:18080/"


def measure(_):
    start = time.perf_counter()
    # Do not use any environment proxy or credentials.
    opener = build_opener(ProxyHandler({}))
    with opener.open(URL, timeout=10) as response:
        first_byte = response.read(1)
        ttfb = (time.perf_counter() - start) * 1000
        if response.status != 200 or not first_byte:
            raise RuntimeError("Unexpected HTTP response")
        response.read()
    return ttfb, (time.perf_counter() - start) * 1000


def summary(values):
    return {"p50": round(statistics.median(values), 2),
            "p95": round(sorted(values)[math.ceil(len(values) * .95) - 1], 2)}


def main():
    for _ in range(5):
        measure(None)
    for concurrency in (1, 4, 20):
        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            results = list(executor.map(measure, range(100)))
        print(json.dumps({"concurrency": concurrency, "requests": len(results),
                          "ttfb_ms": summary([row[0] for row in results]),
                          "total_ms": summary([row[1] for row in results])}))


if __name__ == "__main__":
    main()
