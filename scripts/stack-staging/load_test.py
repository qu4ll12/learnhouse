"""Load test for MATH_STEPS check_step against a real API + STACK (staging).

    cd apps/api && uv run python ../../scripts/stack-staging/load_test.py \
        --api https://staging.example.org --seed stack_seed.json --users users.json \
        --concurrency 20 --duration 60        # password in env LH_LEARNER_PASSWORD

Each virtual learner loops over chains, sending every step as
(previous = equation + earlier steps joined by "\n", current = the step).
Never prints tokens or passwords.
"""
import argparse
import asyncio
import collections
import json
import os
import random
import sys
import time

import httpx

# key: (problem, correct chain, wrong chain), from tests/services/math_steps/test_stack_live.py
CHAINS = {
    "quadratic": ("x^2-5*x+6=0", ["(x-2)*(x-3)=0", "x=2 or x=3"], ["(x-2)*(x-3)=0", "x=2"]),
    "irrational": ("x^2-4*x+1=0",
                   ["(x-2)^2=3", "x-2=sqrt(3) or x-2=-sqrt(3)", "x=2+sqrt(3) or x=2-sqrt(3)"],
                   ["(x-2)^2=3", "x-2=sqrt(3)", "x=2+sqrt(3)"]),
    "denominator": ("x^2/(x-1)=1/(x-1)", ["(x^2-1)/(x-1)=0", "x+1=0", "x=-1"], ["x^2=1", "x=1 or x=-1"]),
    "abs": ("abs(x-1)=3", ["x-1=3 or x-1=-3", "x=4 or x=-2"], ["x-1=3", "x=4"]),
    "inequality": ("-2*x>4", ["x<-2"], ["x>-2"]),
    "quad_inequality": ("x^2-5*x+6<0", ["(x-2)*(x-3)<0", "x>2 and x<3"], ["(x-2)*(x-3)<0", "x<2 or x>3"]),
    "system": ("x+y=3 and x-y=1", ["2*x=4 and x-y=1", "x=2 and y=1"], ["2*x=4 and x-y=1", "x=2 and y=2"]),
}


def expand(problem, steps):
    """[(previous, current)] for each step of a chain."""
    return [("\n".join([problem, *steps[:i]]), s) for i, s in enumerate(steps)]


def percentile(values, p):
    """Nearest-rank percentile, p in 0..100; None for no data."""
    if not values:
        return None
    s = sorted(values)
    return s[max(0, min(len(s) - 1, -(-len(s) * p // 100) - 1))] if p else s[0]


def _prefixed(prefix, v):
    return v if v.startswith(prefix + "_") else f"{prefix}_{v}"


class Stats:
    def __init__(self):
        self.lat, self.lat200, self.latgraded = [], [], []
        self.outcome = collections.Counter()
        self.bad_correct = self.n_correct = self.bad_wrong = self.n_wrong = 0

    def record(self, outcome, dt):
        self.outcome[outcome] += 1
        self.lat.append(dt)
        if outcome in ("valid", "invalid", "check_failed") or outcome.startswith("200:"):
            self.lat200.append(dt)
        if outcome in ("valid", "invalid"):
            self.latgraded.append(dt)  # real STACK work; check_failed can be an instant cap rejection


async def learner(c, url_base, tokens, idx, keys, seed, a, stop, st):
    h = {"Authorization": f"Bearer {tokens[idx % len(tokens)]}"}
    rng = random.Random(idx)
    while time.monotonic() < stop:
        key = rng.choice(keys)
        problem, good, bad = CHAINS[key]
        wrong = rng.random() < a.wrong_ratio
        steps = bad if wrong else good
        for i, (prev, cur) in enumerate(expand(problem, steps)):
            if time.monotonic() >= stop:
                return
            t = time.monotonic()
            outcome = "transport"
            try:
                r = await c.post(f"{url_base}/tasks/{seed['tasks'][key]}/check_step", headers=h,
                                 json={"previous": prev, "current": cur})
                code = r.status_code
                if code == 200:
                    s = r.json().get("status")
                    outcome = s if s in ("valid", "invalid", "check_failed") else f"200:{s}"
                else:
                    outcome = "429" if code == 429 else "5xx" if code >= 500 else "4xx"
            except httpx.TimeoutException:
                outcome = "timeout"
            except (httpx.TransportError, ValueError):
                pass
            st.record(outcome, time.monotonic() - t)
            last = i == len(steps) - 1
            if not wrong and outcome in ("valid", "invalid"):
                st.n_correct += 1
                st.bad_correct += outcome != "valid"
            if wrong and last and outcome in ("valid", "invalid"):
                st.n_wrong += 1
                st.bad_wrong += outcome == "valid"
            if outcome not in ("valid", "invalid") and not outcome.startswith("200:"):
                await asyncio.sleep(max(1, a.think))  # a real learner does not retry instantly
            elif a.think:
                await asyncio.sleep(a.think)


async def login(c, api, email, pw):
    for _ in range(3):  # login is limited to 30 attempts / 5 min / IP: wait it out instead of failing
        r = await c.post(f"{api}/api/v1/auth/login", data={"username": email, "password": pw})
        if r.status_code != 429:
            break
        wait = int(r.headers.get("Retry-After") or r.json().get("detail", {}).get("retry_after") or 60)
        print(f"login rate limited (30/5min/IP); waiting {wait}s", flush=True)
        await asyncio.sleep(min(wait, 330) + 1)
    r.raise_for_status()
    return r.json()["tokens"]["access_token"]


async def main(a):
    seed = json.load(open(a.seed))
    keys = a.chains.split(",")
    for k in keys:
        if k not in CHAINS or k not in seed["tasks"]:
            sys.exit(f"chain {k!r} unknown or missing from seed file")
    api = a.api.rstrip("/")
    limits = httpx.Limits(max_connections=a.concurrency + 10)
    async with httpx.AsyncClient(timeout=a.timeout, limits=limits) as c:
        if a.tokens_file:
            tokens = json.load(open(a.tokens_file))
        else:
            pw = os.environ.get("LH_LEARNER_PASSWORD") or sys.exit("set LH_LEARNER_PASSWORD")
            users = json.load(open(a.users))
            sem = asyncio.Semaphore(5)

            async def one(u):
                async with sem:
                    return await login(c, api, u, pw)
            tokens = await asyncio.gather(*(one(u) for u in users))
        per_user = a.concurrency / len(tokens)
        est = per_user * 60 / (a.est_latency + a.think)
        print(f"learners={a.concurrency} users={len(tokens)} est. checks/min/user ~{est:.0f}")
        if est > 30:
            print("WARNING: above 30 checks/min/user: expect 429s, which measure the rate limiter, not STACK."
                  " Use more users (>= concurrency*60/(30*(latency+think))) or a larger --think.")
        base = f"{api}/api/v1/assignments/{_prefixed('assignment', seed['assignment_uuid'])}"
        st = Stats()
        t0 = time.monotonic()
        stop = t0 + a.duration
        await asyncio.gather(*(learner(c, base, tokens, i, keys, seed, a, stop, st) for i in range(a.concurrency)))
        elapsed = time.monotonic() - t0
    report(st, elapsed, a)


def report(st, elapsed, a):
    n = len(st.lat)
    pct = lambda v, p: "-" if not v else f"{percentile(v, p):.2f}"
    print(f"\nrequests={n} elapsed={elapsed:.1f}s throughput={n / elapsed:.1f} req/s")
    for name, v in (("all", st.lat), ("200 only", st.lat200), ("graded (valid/invalid only)", st.latgraded)):
        print(f"latency {name} p50={pct(v, 50)} p95={pct(v, 95)} p99={pct(v, 99)} max={pct(v, 100)} (s)")
    print("outcomes:")
    for k, v in sorted(st.outcome.items(), key=lambda kv: -kv[1]):
        print(f"  {k:14s} {v:6d} {100 * v / n:5.1f}%")
    print(f"sanity: correct-chain steps not valid: {st.bad_correct}/{st.n_correct}; "
          f"wrong-chain final steps valid: {st.bad_wrong}/{st.n_wrong} (both should be ~0 when not overloaded)")
    if a.json_out:
        pc = lambda v, p: percentile(v, p)
        json.dump({"requests": n, "elapsed_s": elapsed, "req_per_s": n / elapsed,
                   "latency_all": {p: pc(st.lat, p) for p in (50, 95, 99, 100)},
                   "latency_200": {p: pc(st.lat200, p) for p in (50, 95, 99, 100)},
                   "latency_graded": {p: pc(st.latgraded, p) for p in (50, 95, 99, 100)},
                   "outcomes": dict(st.outcome), "bad_correct": st.bad_correct, "n_correct": st.n_correct,
                   "bad_wrong": st.bad_wrong, "n_wrong": st.n_wrong, "concurrency": a.concurrency}, open(a.json_out, "w"), indent=1)


def self_test():
    v = list(range(1, 101))
    assert percentile(v, 50) == 50 and percentile(v, 95) == 95 and percentile(v, 99) == 99 and percentile(v, 100) == 100
    assert percentile([3.0], 99) == 3.0 and percentile([], 50) is None
    assert expand("P", ["a", "b", "c"]) == [("P", "a"), ("P\na", "b"), ("P\na\nb", "c")]
    for problem, good, bad in CHAINS.values():
        assert len(expand(problem, good)) == len(good) and len(expand(problem, bad)) == len(bad)
    assert _prefixed("assignment", "abc") == "assignment_abc" == _prefixed("assignment", "assignment_abc")
    print("self-test ok")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--api", help="base URL, e.g. https://staging.example.org")
    p.add_argument("--seed", default="stack_seed.json")
    p.add_argument("--users", help="JSON list of learner emails; password in env LH_LEARNER_PASSWORD")
    p.add_argument("--tokens-file", help="JSON list of bearer tokens (alternative to --users)")
    p.add_argument("--concurrency", type=int, default=10)
    p.add_argument("--duration", type=float, default=60)
    p.add_argument("--think", type=float, default=0, help="seconds between a learner's checks")
    p.add_argument("--chains", default=",".join(CHAINS))
    p.add_argument("--wrong-ratio", type=float, default=0.3)
    p.add_argument("--timeout", type=float, default=30)
    p.add_argument("--est-latency", type=float, default=1.5, help="assumed latency for the rate-limit warning")
    p.add_argument("--json-out")
    a = p.parse_args()
    if a.self_test:
        self_test()
    elif not a.api or not (a.users or a.tokens_file):
        p.error("--api and (--users or --tokens-file) are required")
    else:
        asyncio.run(main(a))
