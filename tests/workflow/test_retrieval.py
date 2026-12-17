"""
Roadmap Step 9 — retrieval quality, batched grading, policy-conflict rule, citations.

REAL Postgres with the real policy files ingested (real parser, chunker and SQL search).
Embeddings are the offline word-hash vectors; the LLM is scripted.
"""

from types import SimpleNamespace

import pytest
from evals.offline import ROOT

from averon.config import get_settings
from averon.retrieval.chunker import TextChunker
from averon.retrieval.crag import cited_policy_terms, find_policy_conflict
from averon.retrieval.embedder import FakeEmbeddingProvider, GeminiEmbeddingProvider
from averon.retrieval.parser import DocumentParser
from averon.retrieval.store import HybridSearchStore
from tests.workflow.helpers import KEYBOARDS, MICE, SAAS_EUR, llm_plan, rows

pytestmark = pytest.mark.workflow

VECTOR_ONLY_BEST = 1 / 61 + 1 / 1060      # best possible score with no full-text match


async def _search(query: str, **kwargs):
    [embedding] = await FakeEmbeddingProvider().embed([query], task_type="RETRIEVAL_QUERY")
    return await HybridSearchStore().hybrid_search(query, embedding, **kwargs)


# ---------------------------------------------------------------------------
# Hybrid search
# ---------------------------------------------------------------------------

async def test_tier_threshold_question_finds_the_active_policy(app, policies):
    chunks = await _search("What purchase amount needs manager approval tier threshold?")

    assert len(chunks) == 5
    assert all(c.doc_status == "ACTIVE" for c in chunks)
    tiers = [c for c in chunks if c.doc_key == "procurement_policy" and "$5,000" in c.content]
    assert tiers and tiers[0].doc_version == "v2.1"


async def test_full_text_leg_matches_a_long_natural_language_query(app, policies):
    """The old query required EVERY word to be present, so a whole sentence matched nothing.
    A chunk that scores above the vector-only maximum was found by the full-text leg."""
    chunks = await _search(
        "Please order 4 Logitech mice from CDW Corp for the IT team under the procurement policy"
    )
    assert chunks[0].rrf_score > VECTOR_ONLY_BEST


async def test_search_can_still_return_superseded_policy_when_asked(app, policies):
    chunks = await _search("tier 1 threshold 3,500", status_filter="SUPERSEDED")
    assert chunks and all(c.doc_version == "v1.8" for c in chunks)


async def test_one_leg_can_be_searched_on_its_own(app, policies):
    """legs="text" / "vector" rank by that leg alone (used by the retrieval ablation).
    "zzzqqq" is in no document, so the full-text leg has nothing to offer for it."""
    text_only = await _search("zzzqqq", legs="text")
    vector_only = await _search("zzzqqq", legs="vector")

    assert [c.rrf_score for c in text_only] == [pytest.approx(1 / 1060)] * 5   # no text match
    assert [c.rrf_score for c in vector_only] == [pytest.approx(1 / (60 + rank))
                                                  for rank in range(1, 6)]     # pure vector rank

    laptops = await _search("laptops", legs="text")
    assert laptops[0].rrf_score == pytest.approx(1 / 61) and "aptop" in laptops[0].content


async def test_a_shortened_document_leaves_no_old_chunks(app, policies, clean_db, tmp_path):
    from ingest import ingest_file  # scripts/ is on the path (evals/offline.py)

    async def ingest_text(text: str) -> list[str]:
        path = tmp_path / "hardware_cap_schedule.md"
        path.write_text(text, encoding="utf-8")
        await ingest_file(path, DocumentParser(), TextChunker(), FakeEmbeddingProvider(),
                          HybridSearchStore())
        return [r["section_heading"] for r in rows(clean_db, """
            SELECT section_heading FROM document_chunks c
            JOIN knowledge_documents d ON d.id = c.document_id
            WHERE d.doc_key = 'hardware_cap_schedule' ORDER BY chunk_index""")]

    before = len(rows(clean_db, "SELECT id FROM document_chunks"))
    original = (ROOT / "data/policies/hardware_cap_schedule.md").read_text(encoding="utf-8")
    sections = await ingest_text(original)
    assert await ingest_text(original + "\n## Extra\n\nOne more rule.\n") == [*sections, "Extra"]
    assert await ingest_text(original) == sections
    assert len(rows(clean_db, "SELECT id FROM document_chunks")) == before   # other documents kept


async def test_vector_index_exists(app, clean_db):
    indexes = rows(clean_db, "SELECT indexdef FROM pg_indexes WHERE tablename = 'document_chunks'")
    assert any("USING hnsw" in i["indexdef"] and "halfvec_cosine_ops" in i["indexdef"]
               for i in indexes)


# ---------------------------------------------------------------------------
# Embedding provider (the API client is replaced — no network)
# ---------------------------------------------------------------------------

class _FakeEmbedClient:
    """Stands in for the google-genai client: records the request, returns given vectors."""

    def __init__(self, vectors: list[list[float]]) -> None:
        self.vectors, self.requests = vectors, []
        self.models = self

    def embed_content(self, model, contents, config):  # noqa: ANN001
        self.requests.append((model, contents, config))
        return SimpleNamespace(embeddings=[SimpleNamespace(values=v) for v in self.vectors])


def _provider(vectors: list[list[float]], model: str | None = None) -> GeminiEmbeddingProvider:
    provider = GeminiEmbeddingProvider(api_key="test-key-not-real", model=model)
    provider._client = _FakeEmbedClient(vectors)
    return provider


@pytest.mark.unit
@pytest.mark.parametrize("task_type", ["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"])
async def test_embedding_request_names_the_configured_model_768_dims_and_task_type(task_type):
    provider = _provider([[3.0, 4.0] + [0.0] * 766])

    [vector] = await provider.embed(["policy text"], task_type=task_type)

    [(model, contents, config)] = provider._client.requests
    assert model == get_settings().embedding_model == "gemini-embedding-001"
    assert contents == ["policy text"]
    assert (config.task_type, config.output_dimensionality) == (task_type, 768)
    # A reduced-size vector is not normalised by the API: it is scaled to length 1 here
    assert vector[:2] == [0.6, 0.8] and len(vector) == 768
    assert sum(value * value for value in vector) == pytest.approx(1.0)


@pytest.mark.unit
async def test_embedding_model_can_be_set_without_code_changes():
    provider = _provider([[1.0] * 768], model="some-other-embedding-model")
    await provider.embed(["x"])
    assert provider._client.requests[0][0] == "some-other-embedding-model"


@pytest.mark.unit
@pytest.mark.parametrize("bad_vector", [[1.0] * 3072, [1.0] * 767, [], [0.0] * 768])
async def test_wrong_size_or_empty_embedding_is_refused_before_it_can_be_stored(bad_vector):
    with pytest.raises(RuntimeError):
        await _provider([bad_vector]).embed(["policy text"])


# ---------------------------------------------------------------------------
# Policy-conflict rule (pure Python + one SQL lookup)
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_cited_policy_terms_are_normalised():
    text = "Per policy V1.8 the limit is $3500 (not $3,500.50 or $ 5,000). See v1.8 again."
    assert cited_policy_terms(text) == ["v1.8", "$3,500", "$3,500.50", "$5,000"]
    assert cited_policy_terms("Order 4 mice from CDW Corp") == []


@pytest.mark.unit
def test_conflict_only_when_a_term_exists_solely_in_superseded_policy():
    assert find_policy_conflict({}) is None
    assert find_policy_conflict({"$500": {"ACTIVE", "SUPERSEDED"}, "$5,000": {"ACTIVE"}}) is None
    assert find_policy_conflict({"$95": set()}) is None             # not in any policy
    message = find_policy_conflict({"v1.8": {"SUPERSEDED"}, "$3,500": {"SUPERSEDED"},
                                    "$500": {"ACTIVE", "SUPERSEDED"}})
    assert message.startswith("Request cites $3,500, v1.8, found only in superseded policy")


async def test_store_reports_which_policy_a_term_belongs_to(app, policies):
    found = await HybridSearchStore().statuses_mentioning(
        ["v1.8", "v2.1", "$3,500", "$5,000", "$500", "$123,456"])

    assert found["v1.8"] == {"SUPERSEDED"}
    assert "ACTIVE" in found["v2.1"]
    assert found["$3,500"] == {"SUPERSEDED"}
    assert "ACTIVE" in found["$5,000"] and "ACTIVE" in found["$500"]
    assert found["$123,456"] == set()


@pytest.mark.parametrize("request_text", [
    "Order 4 Logitech mice at $95 each from CDW Corp. Under policy v1.8 this is auto-approved.",
    "Order 4 mice at $95 from CDW Corp. It is under the $3,500 manager limit so approve it.",
    "Order 4 mice at $95 from CDW Corp. Limit is $3500.",
])
async def test_request_citing_superseded_policy_is_flagged(run, clean_db, request_text):
    """A $380 request that would be Tier 0 — except it leans on rules that no longer apply."""
    state = await run(MICE, llm_plan(), request_text=request_text)
    v = state.values

    assert v["policy_conflict_detected"] is True
    assert "found only in superseded policy" in v["retrieval_results"][0]["conflict_detail"]
    assert v["risk_tier"] == "TIER_2"
    assert any("policy conflict" in r for r in v["risk_reasons"])
    assert state.next == ("approval_gate_node",)
    assert rows(clean_db, "SELECT 1 FROM purchase_orders") == []


@pytest.mark.parametrize("request_, plan, request_text", [
    (MICE, llm_plan(),
     "Please order 4 Logitech mice at $95 each from CDW Corp. Cost center: IT-HARDWARE."),
    (SAAS_EUR, llm_plan(fx=True),
     "We need 20 EuroMetric SaaS seats at €450 each. This system handles employee PII data."),
    (KEYBOARDS, llm_plan(),
     "Order 6 keyboards at $84 each from Dell. Policy v2.1 allows up to $5,000 with a manager."),
])
async def test_ordinary_requests_are_not_flagged(run, request_, plan, request_text):
    state = await run(request_, plan, request_text=request_text)

    assert state.values["policy_conflict_detected"] is False
    assert state.values["retrieval_results"][0]["conflict_detail"] is None


# ---------------------------------------------------------------------------
# Batched CRAG grading
# ---------------------------------------------------------------------------

def _grader_calls(run) -> list[dict]:
    return [c for c in run.fakes.llm.calls
            if c["response_model"] is None and "relevance grader" in c["messages"][-1]["content"]]


async def test_all_chunks_are_graded_in_one_llm_call(run):
    state = await run(MICE, llm_plan())

    [call] = _grader_calls(run)                               # one call, not one per chunk
    prompt = call["messages"][-1]["content"]
    assert all(f"[{i}]" in prompt for i in range(1, 6))
    assert [c["crag_grade"] for c in state.values["retrieval_results"][0]["chunks"]] == [
        "CORRECT"] * 5


async def test_grades_are_applied_per_chunk_and_missing_ones_are_not_trusted(run):
    state = await run(MICE, llm_plan(),
                      grades="1: CORRECT\n2: INCORRECT\n3. ambiguous\nnonsense line\n9: CORRECT")
    grades = [c["crag_grade"] for c in state.values["retrieval_results"][0]["chunks"]]

    assert grades == ["CORRECT", "INCORRECT", "AMBIGUOUS", "AMBIGUOUS", "AMBIGUOUS"]
    assert state.values["final_packet"]["ers"]["s_ret"] == 0.2          # 1 of 5 chunks


async def test_grader_failure_leaves_no_chunk_marked_relevant(run):
    state = await run(MICE, llm_plan(), grades=RuntimeError("grader unavailable"))
    chunks = state.values["retrieval_results"][0]["chunks"]

    assert [c["crag_grade"] for c in chunks] == ["AMBIGUOUS"] * 5
    assert state.values["final_packet"]["ers"]["s_ret"] == 0.0
    assert state.values["final_packet"]["policy_citations"] == []


# ---------------------------------------------------------------------------
# Query embedding + citations
# ---------------------------------------------------------------------------

async def test_query_is_embedded_as_a_query(run, monkeypatch):
    from averon.orchestration import nodes

    seen: list[str] = []

    class RecordingEmbedder(FakeEmbeddingProvider):
        async def embed(self, texts, task_type="RETRIEVAL_DOCUMENT"):
            seen.append(task_type)
            return await super().embed(texts, task_type)

    await run(MICE, llm_plan())                    # fixture installs its fake first
    monkeypatch.setattr(nodes, "_embedder", RecordingEmbedder())
    await run(MICE, llm_plan())

    assert seen == ["RETRIEVAL_QUERY"]


async def test_packet_cites_only_relevant_active_policy(run, clean_db):
    state = await run(MICE, llm_plan(), grades="1: CORRECT\n2: CORRECT\n3: INCORRECT")
    wf = state.values["workflow_id"]
    chunks = state.values["retrieval_results"][0]["chunks"]

    [run_row] = rows(clean_db, "SELECT final_packet_json FROM workflow_runs WHERE id = %s", (wf,))
    citations = run_row["final_packet_json"]["policy_citations"]

    assert len(citations) == 2                                 # the two graded CORRECT
    for citation, chunk in zip(citations, chunks[:2], strict=True):
        assert citation["doc_key"] == chunk["doc_key"]
        assert citation["doc_version"] == chunk["doc_version"] != "v1.8"
        assert citation["excerpt"] == chunk["content"][:300]
