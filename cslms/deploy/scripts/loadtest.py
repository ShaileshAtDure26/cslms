"""CSLMS load test (NFR-07) — dependency-light: Python 3.12 + httpx.

Simulates a mix of portal users (list/search/detail/comment) and staff (triage queue,
search with facets, ticket detail). Reports p50/p95/p99 per endpoint class and error rate.

    python deploy/scripts/loadtest.py --base http://localhost:8088 --users 100 --duration 60 \
        --password '<demo password>'

Targets (spec NFR-07): CRUD p95 < 200 ms; complex search/dashboard p95 < 1.5 s at
500 concurrent staff + 5,000 portal users on production hardware. Numbers from a
single developer laptop running every container are a floor, not a capacity claim.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random
import statistics
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

import httpx

CRUD = {"GET ticket", "GET comments", "POST comment", "GET list"}


async def login(c: httpx.AsyncClient, email: str, pw: str) -> str:
    r = await c.post("/api/v1/auth/login", json={"email": email, "password": pw})
    r.raise_for_status()
    return r.json()["access_token"]


async def user_loop(c, token, kind, stop_at, lat, errors, keys, think=(0.2, 1.0)):
    h = {"Authorization": f"Bearer {token}"}
    rnd = random.Random()
    await asyncio.sleep(rnd.uniform(0, think[1]))    # stagger the start so users do not arrive in lock-step
    while time.monotonic() < stop_at:
        if kind == "customer":
            action = rnd.choices(["GET list", "SEARCH", "GET ticket", "GET comments", "POST comment"],
                                 weights=[30, 20, 30, 15, 5])[0]
        else:
            action = rnd.choices(["QUEUE", "SEARCH", "GET ticket", "GET comments", "DASHBOARD"],
                                 weights=[30, 30, 25, 10, 5])[0]
        key = rnd.choice(keys[kind]) if keys[kind] else None
        t0 = time.perf_counter()
        try:
            if action == "GET list":
                r = await c.get("/api/v1/tickets?limit=25", headers=h)
            elif action == "SEARCH":
                r = await c.post("/api/v1/tickets/search", headers=h, json={"q": rnd.choice(["export", "invoice", "report", "login"]), "limit": 25})
            elif action == "QUEUE":
                r = await c.get("/api/v1/triage/queue?limit=50", headers=h)
            elif action == "DASHBOARD":
                r = await c.get("/api/v1/reports/dashboard?days=30", headers=h)
            elif action == "GET ticket":
                r = await c.get(f"/api/v1/tickets/{key}", headers=h)
            elif action == "GET comments":
                r = await c.get(f"/api/v1/tickets/{key}/comments", headers=h)
            else:
                r = await c.post(f"/api/v1/tickets/{key}/comments", headers=h, json={"content": "load-test reply"})
            ok = r.status_code < 400
        except httpx.HTTPError:
            ok = False
        lat[action].append((time.perf_counter() - t0) * 1000)
        if not ok:
            errors[action] += 1
        await asyncio.sleep(rnd.uniform(*think))        # think time


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))] if xs else 0.0


async def bootstrap(a) -> tuple[str, str, dict[str, list[str]]]:
    """Log in ONCE (the login endpoint is rate-limited per IP) and fetch sample keys."""
    async with httpx.AsyncClient(base_url=a.base, timeout=30) as c:
        tok_c, tok_s = await login(c, a.customer, a.password), await login(c, a.staff, a.password)
        keys = {}
        for kind, tok in (("customer", tok_c), ("staff", tok_s)):
            r = await c.get("/api/v1/tickets?limit=100", headers={"Authorization": f"Bearer {tok}"})
            keys[kind] = [t["key"] for t in r.json()["items"]]
    return tok_c, tok_s, keys


async def run_slice(a, users: int, first_staff: int, tok_c: str, tok_s: str,
                    keys: dict[str, list[str]]) -> tuple[dict, dict, float]:
    """One process's share of the virtual users (own client + event loop)."""
    limits = httpx.Limits(max_connections=users + 10, max_keepalive_connections=users + 10)
    async with httpx.AsyncClient(base_url=a.base, timeout=60, limits=limits) as c:
        lat: dict[str, list[float]] = defaultdict(list)
        errors: dict[str, int] = defaultdict(int)
        stop = time.monotonic() + a.duration
        t0 = time.monotonic()
        await asyncio.gather(*[user_loop(c, tok_s if i < first_staff else tok_c, "staff" if i < first_staff else "customer",
                                         stop, lat, errors, keys, (a.think_min, a.think_max)) for i in range(users)])
        return dict(lat), dict(errors), time.monotonic() - t0


def _proc(args) -> tuple[dict, dict, float]:
    a, users, staff, tok_c, tok_s, keys = args
    return asyncio.run(run_slice(a, users, staff, tok_c, tok_s, keys))


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8088")
    ap.add_argument("--users", type=int, default=100)
    ap.add_argument("--staff-ratio", type=float, default=0.1)   # spec ratio 500 : 5,000
    ap.add_argument("--duration", type=int, default=60)
    ap.add_argument("--password", required=True)
    ap.add_argument("--customer", default="alice@demo.example.com")
    ap.add_argument("--staff", default="lead@demo.example.com")
    ap.add_argument("--think-min", type=float, default=0.2,
                    help="seconds between a user's actions (min). Humans: ~5; the default stresses ~10x human pace")
    ap.add_argument("--think-max", type=float, default=1.0, help="seconds between a user's actions (max). Humans: ~15")
    ap.add_argument("--procs", type=int, default=max(1, min(8, (os.cpu_count() or 2) - 1)),
                    help="generator processes; one asyncio client per process (a single process saturates first)")
    a = ap.parse_args()
    n_staff = max(1, int(a.users * a.staff_ratio))
    procs = max(1, min(a.procs, a.users))
    shares = [a.users // procs + (1 if i < a.users % procs else 0) for i in range(procs)]
    staff_shares = [n_staff // procs + (1 if i < n_staff % procs else 0) for i in range(procs)]
    tok_c, tok_s, keys = await bootstrap(a)
    with ProcessPoolExecutor(max_workers=procs) as ex:
        parts = list(ex.map(_proc, [(a, u, st, tok_c, tok_s, keys)
                                    for u, st in zip(shares, staff_shares, strict=True)]))
    lat: dict[str, list[float]] = defaultdict(list)
    errors: dict[str, int] = defaultdict(int)
    for la, er, _ in parts:
        for k, v in la.items():
            lat[k].extend(v)
        for k, v in er.items():
            errors[k] += v
    elapsed = max(e for _, _, e in parts)
    total = sum(len(v) for v in lat.values())
    print(f"\nvirtual users: {a.users} ({n_staff} staff / {a.users - n_staff} portal), think {a.think_min}-{a.think_max}s, "
          f"duration {elapsed:.0f}s, "
          f"requests {total}, throughput {total / elapsed:.1f} req/s, errors {sum(errors.values())}")
    print(f"{'endpoint':<14}{'n':>7}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}{'max ms':>9}{'err':>5}  target")
    for k in sorted(lat):
        v = lat[k]
        target = "p95<200" if k in CRUD else "p95<1500"
        limit = 200 if k in CRUD else 1500
        flag = "PASS" if pct(v, 95) < limit else "MISS"
        print(f"{k:<14}{len(v):>7}{statistics.median(v):>9.0f}{pct(v, 95):>9.0f}{pct(v, 99):>9.0f}{max(v):>9.0f}"
              f"{errors[k]:>5}  {target} {flag}")


if __name__ == "__main__":
    asyncio.run(main())
