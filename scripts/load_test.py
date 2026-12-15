#!/usr/bin/env python3
"""
Local load and memory test of the PRODUCTION Docker image (read-only endpoints).

    docker build -t averon-api:load .
    uv run python scripts/load_test.py --image averon-api:load [--cpus 0.1]

What it does (everything is created, used and removed by this script):
  1. An INTERNAL Docker network: containers on it can reach each other and nothing else,
     so the app cannot call an LLM, embedding or FX provider even by mistake.
  2. A temporary Postgres (pgvector) on that network: migrations, seed data and 400
     synthetic workflows.
  3. The app container: one Uvicorn worker, 512 MiB memory limit (Render Free), no swap,
     listening on a non-default PORT.
  4. A separate load-generator container (this same file, run with --generate) that calls
     the health and authenticated read endpoints at increasing concurrency.
  5. After every level, the app container's own memory is read from its cgroup — the
     load generator and Postgres are separate containers and are not counted.

It does NOT measure memory or latency during real LLM calls: no workflow is submitted,
because no provider is reachable. That is a Step 16 measurement.
"""

import argparse
import asyncio
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
NET, DB, APP = "averon-load-net", "averon-load-db", "averon-load-app"
DB_URL = f"postgresql://averon:averon@{DB}:5432/averon_load"
PORT = 10000                      # not the default 8000: proves $PORT is honoured
MEMORY_LIMIT_MIB = 512
LEVELS = (1, 5, 10, 25, 50)       # concurrent clients
SECONDS_PER_LEVEL = 10

SYNTHETIC_ROWS = """
INSERT INTO workflow_runs
    (id, thread_id, idempotency_key, user_id, raw_request, status, risk_tier,
     extracted_json, final_packet_json, ers_score, total_tokens, latency_ms)
SELECT g.id, g.id::text, 'load-' || g.n,
       (SELECT id FROM users WHERE email = 'requester@averon.demo'), 'synthetic load-test request',
       (ARRAY['COMPLETED','COMPLETED','REJECTED','AWAITING_APPROVAL'])[1 + g.n % 4],
       (ARRAY['TIER_0','TIER_1','TIER_2'])[1 + g.n % 3],
       '{"vendor_name":"CDW Corp","item_description":"mice","quantity":4,"unit_price":95,'
       '"currency":"USD"}',
       CASE WHEN g.n % 4 = 3 THEN NULL ELSE '{"status":"COMPLETED","total_usd":380.0}'::jsonb END,
       0.9, 1200, 3000
FROM (SELECT n, uuid_generate_v4() AS id FROM generate_series(1, 400) AS n) AS g;

INSERT INTO approval_requests
    (workflow_id, required_role, action_name, proposed_args, risk_reasons, expires_at)
SELECT id, 'MANAGER', 'create_purchase_order',
       '{"vendor_name":"CDW Corp","cost_center":"IT-HARDWARE","amount_usd":"380.00"}', '[]',
       NOW() + INTERVAL '48 hours'
FROM workflow_runs WHERE status = 'AWAITING_APPROVAL';

INSERT INTO tool_invocations (workflow_id, step_id, tool_name, args_json, result_json, status)
SELECT id, 'S1', 'lookup_vendor', '{"vendor_name":"CDW Corp"}',
       '{"ok":true,"data":{"vendor_id":"CDW-001","status":"PREFERRED"}}', 'SUCCESS'
FROM workflow_runs;

INSERT INTO audit_logs (workflow_id, actor_type, event_type, payload_json)
SELECT id, 'SYSTEM', 'WORKFLOW_COMPLETED', '{"risk_tier":"TIER_0"}' FROM workflow_runs;
"""


# ---------------------------------------------------------------------------
# Load generator — runs INSIDE its own container (python load_test.py --generate)
# ---------------------------------------------------------------------------

async def generate(base: str, concurrency: int, seconds: int) -> dict:
    """Call the read endpoints with `concurrency` clients for `seconds`. Returns the numbers."""
    import httpx

    requester = {"Authorization": f"Bearer {os.environ['LOAD_REQUESTER_KEY']}"}
    finance = {"Authorization": f"Bearer {os.environ['LOAD_FINANCE_KEY']}"}

    async with httpx.AsyncClient(base_url=base, timeout=30) as client:
        listed = (await client.get("/api/v1/workflows?limit=5", headers=requester)).json()
        one = listed["items"][0]["workflow_id"]
        calls = [
            ("/health", {}), ("/ready", {}),
            ("/api/v1/workflows?limit=20", requester),
            ("/api/v1/workflows?limit=20&offset=200&status=COMPLETED", finance),
            (f"/api/v1/workflows/{one}/status", requester),
            (f"/api/v1/workflows/{one}/trace", requester),
            ("/api/v1/workflows/stats", finance),
            ("/api/v1/approvals/pending", finance),
            ("/api/v1/documents", requester),
        ]
        times, statuses, deadline = [], {}, time.monotonic() + seconds

        async def worker(start: int) -> None:
            i = start
            while time.monotonic() < deadline:
                path, headers = calls[i % len(calls)]
                i += 1
                began = time.monotonic()
                try:
                    code = str((await client.get(path, headers=headers)).status_code)
                except httpx.HTTPError as exc:
                    code = type(exc).__name__          # timeout / connection error
                times.append((time.monotonic() - began) * 1000)
                statuses[code] = statuses.get(code, 0) + 1

        await asyncio.gather(*[worker(n) for n in range(concurrency)])

    times.sort()

    def pct(p: float) -> float:
        return round(times[min(len(times) - 1, int(len(times) * p))], 1)

    return {"concurrency": concurrency, "requests": len(times),
            "per_second": round(len(times) / seconds, 1),
            "p50_ms": pct(0.50), "p95_ms": pct(0.95), "p99_ms": pct(0.99),
            "max_ms": round(times[-1], 1), "statuses": statuses}


# ---------------------------------------------------------------------------
# Orchestration — runs on the host
# ---------------------------------------------------------------------------

def docker(*args: str, check: bool = True, env: dict | None = None) -> str:
    """Run a docker command and return its output. Secrets go in `env`, never in `args`."""
    done = subprocess.run(["docker", *args], capture_output=True, text=True,
                          env={**os.environ, **(env or {})})
    if check and done.returncode != 0:
        raise RuntimeError(f"docker {args[0]} failed: {done.stderr.strip()[-400:]}")
    return done.stdout.strip()


def cleanup() -> None:
    docker("rm", "-f", APP, f"{APP}-default-port", DB, check=False)
    docker("network", "rm", NET, check=False)


def memory_mib(what: str) -> float:
    """The app container's own memory, from its cgroup (memory.current / memory.peak)."""
    return round(int(docker("exec", APP, "cat", f"/sys/fs/cgroup/memory.{what}")) / 2**20, 1)


def wait_for(name: str, port: int, path: str, image: str) -> float:
    """Seconds until GET path answers 200 (asked from another container on the network)."""
    probe = (f"import urllib.request,sys\n"
             f"try: sys.exit(0 if urllib.request.urlopen('http://{name}:{port}{path}',"
             f"timeout=2).status == 200 else 1)\nexcept Exception: sys.exit(1)")
    began = time.monotonic()
    while time.monotonic() - began < 300:      # slow on purpose with a small CPU limit
        done = subprocess.run(["docker", "run", "--rm", "--network", NET, image,
                               "python", "-c", probe], capture_output=True)
        if done.returncode == 0:
            return round(time.monotonic() - began, 1)
        time.sleep(1)
    raise RuntimeError(f"{name}:{port}{path} did not answer 200 within 300 s")


def run(image: str, cpus: str | None) -> dict:
    keys = {f"DEMO_{role}_API_KEY": secrets.token_urlsafe(32)     # never printed or stored
            for role in ("REQUESTER", "MANAGER", "FINANCE")}
    app_env = ["-e", f"NEON_POOL_URL={DB_URL}", "-e", f"NEON_DATABASE_URL={DB_URL}",
               "-e", "APP_ENV=production", "-e", "LANGSMITH_TRACING=false",
               "-e", "GROQ_API_KEY=load-test-not-real", "-e", "GEMINI_API_KEY=load-test-not-real",
               "-e", "DB_POOL_MIN_SIZE=1", "-e", "DB_POOL_MAX_SIZE=3"]   # as in render.yaml

    cleanup()
    docker("network", "create", "--internal", NET)
    docker("run", "-d", "--name", DB, "--network", NET, "-e", "POSTGRES_DB=averon_load",
           "-e", "POSTGRES_USER=averon", "-e", "POSTGRES_PASSWORD=averon", "pgvector/pgvector:pg16")
    for _ in range(60):
        if "accepting" in docker("exec", DB, "pg_isready", "-U", "averon", "-d", "averon_load",
                                 check=False):
            break
        time.sleep(1)

    # Migrations + seed run in one-off containers. The seed needs data/policies, which is
    # deliberately NOT in the image, so it is mounted read-only here only.
    one_off = ["run", "--rm", "--network", NET, *app_env]
    docker(*one_off, image, "python", "scripts/migrate.py")
    docker(*one_off, *[x for k in keys for x in ("-e", k)],
           "-v", f"{ROOT / 'data'}:/app/data:ro", image, "python", "scripts/seed_db.py", env=keys)
    docker("exec", DB, "psql", "-U", "averon", "-d", "averon_load", "-v", "ON_ERROR_STOP=1",
           "-c", SYNTHETIC_ROWS)

    # Default port: with no $PORT the image must listen on 8000
    docker("run", "-d", "--name", f"{APP}-default-port", "--network", NET, *app_env, image)
    default_port_s = wait_for(f"{APP}-default-port", 8000, "/health", image)
    docker("rm", "-f", f"{APP}-default-port")

    # The app under test: 512 MiB, no swap, one worker (image default), non-default port
    limit = ["--memory", f"{MEMORY_LIMIT_MIB}m", "--memory-swap", f"{MEMORY_LIMIT_MIB}m"]
    docker("run", "-d", "--name", APP, "--network", NET, *limit,
           *(["--cpus", cpus] if cpus else []), "-e", f"PORT={PORT}", *app_env, image)
    health_s = wait_for(APP, PORT, "/health", image)
    ready_s = wait_for(APP, PORT, "/ready", image)
    idle = memory_mib("current")

    generator_env = {"LOAD_REQUESTER_KEY": keys["DEMO_REQUESTER_API_KEY"],
                     "LOAD_FINANCE_KEY": keys["DEMO_FINANCE_API_KEY"]}
    levels = []
    for concurrency in LEVELS:
        out = docker("run", "--rm", "--network", NET,
                     "-e", "LOAD_REQUESTER_KEY", "-e", "LOAD_FINANCE_KEY",
                     "-v", f"{Path(__file__).resolve()}:/load/load_test.py:ro", image,
                     "python", "/load/load_test.py", "--generate", f"http://{APP}:{PORT}",
                     str(concurrency), str(SECONDS_PER_LEVEL), env=generator_env)
        level = json.loads(out.splitlines()[-1])
        level["app_memory_after_mib"] = memory_mib("current")
        levels.append(level)

    state = json.loads(docker("inspect", "-f", "{{json .State}}", APP))
    peak = memory_mib("peak")
    oom_events = docker("exec", APP, "cat", "/sys/fs/cgroup/memory.events", check=False)
    errors = {code: n for level in levels for code, n in level["statuses"].items() if code != "200"}
    return {
        "image": image, "cpus": cpus or "not limited", "memory_limit_mib": MEMORY_LIMIT_MIB,
        "workers": 1, "port": PORT,
        "startup": {"default_port_8000_health_s": default_port_s, "health_s": health_s,
                    "ready_s": ready_s},
        "memory_mib": {"idle_after_startup": idle, "peak": peak,
                       "headroom": round(MEMORY_LIMIT_MIB - peak, 1)},
        "oom_killed": state["OOMKilled"], "still_running": state["Running"],
        "cgroup_memory_events": oom_events.replace("\n", ", "),
        "non_200_responses": errors,
        "levels": levels,
        "not_measured": "Memory and latency during real LLM, embedding or FX calls: none is "
                        "reachable from the internal network, and no workflow was submitted.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--image", default="averon-api:load")
    parser.add_argument("--cpus", help='CPU limit for the app container, e.g. "0.1" (Render Free)')
    parser.add_argument("--generate", nargs=3, metavar=("BASE", "CONCURRENCY", "SECONDS"),
                        help="internal: run the load generator (inside its container)")
    args = parser.parse_args()

    if args.generate:
        base, concurrency, seconds = args.generate
        print(json.dumps(asyncio.run(generate(base, int(concurrency), int(seconds)))))
        return

    try:
        report = run(args.image, args.cpus)
    finally:
        cleanup()

    print(json.dumps(report, indent=2))
    failed = (report["oom_killed"] or not report["still_running"]
              or any(not code.startswith(("2", "4")) for code in report["non_200_responses"]))
    if failed:   # an OOM kill, a crash, a 5xx or a timeout
        print("FAILED: see oom_killed / still_running / non_200_responses above")
        sys.exit(1)


if __name__ == "__main__":
    main()
