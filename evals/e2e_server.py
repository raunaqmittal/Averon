"""
The real API for the browser tests (frontend/e2e), started by Playwright.

Auth, demo sessions, Postgres, LangGraph checkpoints, tools and risk rules are real.
Only the LLM, embeddings and FX call are replaced, and the network guard blocks
everything outside this machine. Needs the local test Postgres (see tests/conftest.py).
"""

import asyncio
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

os.environ.update(
    CORS_ALLOWED_ORIGINS="http://localhost:5174",
    DEMO_ENABLED="true",
    DEMO_MAX_CONCURRENT="10",
    DEMO_SESSIONS_PER_HOUR="900", DEMO_SESSIONS_PER_SOURCE_HOUR="900",
    DEMO_PROVIDER_CALLS_PER_HOUR="9000", DEMO_PROVIDER_CALLS_PER_DAY="9000",
    DEMO_PROVIDER_TOKENS_PER_DAY="9000000",
)

from evals import offline  # noqa: E402

offline.prepare_offline()

PORT = 8011
STAFF = [(f"{role.lower()}@averon.test", role, f"e2e-{role.lower()}".ljust(40, "x"))
         for role in ("REQUESTER", "MANAGER", "FINANCE")]


def extract(text: str) -> dict:
    """Stands in for the extraction model. Understands the sentences the tests write."""
    def find(pattern: str):  # noqa: ANN202
        return re.search(pattern, text, re.IGNORECASE)

    what = find(r"\b(?:buy|order)\s+(\d+|one)\s+(.+?)(?=\s+(?:at|from)\b|\.)")
    price = find(r"([$€])([\d,]+(?:\.\d+)?)")
    vendor = find(r"\bfrom\s+(.+?)(?=\s+(?:at|for)\b|\.|$)")
    center = find(r"cost center\s+([A-Z-]+)")
    return {
        "intent": "PURCHASE_REQUEST", "complexity": "LOW",
        "quantity": float(what[1].lower().replace("one", "1")) if what else None,
        "item_description": what[2] if what else None,
        "unit_price": float(price[2].replace(",", "")) if price else None,
        "currency": {"$": "USD", "€": "EUR"}[price[1]] if price else None,
        "vendor_name": vendor[1] if vendor else None,
        "cost_center": center[1].upper() if center else None,
        "handles_pii": bool(find("employee data")),
    }


class BrowserLLM(offline.ScriptedLLM):
    """A request that mentions Friday gets one claim the verifier cannot confirm."""

    async def complete(self, model, messages, response_model=None, max_retries=3):  # noqa: ANN001
        await asyncio.sleep(0.4)   # long enough to see the running steps
        if response_model and response_model.__name__ == "ExtractedRequest":
            text = messages[-1]["content"]
            self.verdicts = ("1: SUPPORTED\n2: UNSUPPORTED\n3: SUPPORTED" if "Friday" in text
                             else offline.ALL_SUPPORTED)
            return response_model(**extract(text)), 0, 0
        return await super().complete(model, messages, response_model, max_retries)


async def main() -> None:
    import uvicorn

    from averon.api.main import create_app
    from averon.config import get_settings
    from averon.orchestration import nodes
    from averon.retrieval.embedder import FakeEmbeddingProvider

    await offline.reset_db(get_settings().neon_pool_url, STAFF)
    nodes._gateway.complete = BrowserLLM({}).complete
    nodes._registry._fx.get_rate = offline.seeded_fx_rate
    nodes._embedder = FakeEmbeddingProvider()
    app = create_app()
    async with app.router.lifespan_context(app):
        await offline.ingest_policies()
        await uvicorn.Server(uvicorn.Config(
            app, host="127.0.0.1", port=PORT, log_level="warning", lifespan="off")).serve()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
