"""
Corrective RAG (CRAG) grader + policy-conflict rule.

Grading — ONE LLM call (tier_fast, through LLMGateway) grades all retrieved chunks:
  - CORRECT   → relevant, used as evidence
  - AMBIGUOUS → partially relevant (also the grade when the LLM gives no usable answer)
  - INCORRECT → irrelevant, discarded

Policy conflict — pure Python, no LLM: a request that cites a policy version or a dollar
threshold found ONLY in superseded policy (e.g. "v1.8", "$3,500") is relying on rules
that no longer apply.
"""

import re

from averon.llm.gateway import LLMGateway
from averon.schemas.evidence import CRAGGrade, EvidenceChunk, RetrievalResult

GRADER_PROMPT = """\
You are a document relevance grader for purchase reviews. The query names a purchase. Excerpts are
general rules, so they rarely name the exact item or vendor. Classify EACH chunk as:
- CORRECT   → Contains a rule, limit, category or vendor entry that applies to this purchase.
- AMBIGUOUS → About purchasing, but contains no rule that applies to this purchase.
- INCORRECT → Unrelated to this purchase.

Respond with exactly one line per chunk, in this format:
<chunk_number>: <GRADE>

Query: {query}

Chunks:
{chunks}
"""

# INCORRECT is listed first so it is not matched as "CORRECT"
_GRADE = re.compile(r"\s*\[?(\d+)\]?\s*[:.)\-]\s*(INCORRECT|AMBIGUOUS|CORRECT)", re.IGNORECASE)

# A dollar amount ("$3,500", "$3500") or a policy version ("v1.8")
_POLICY_TERM = re.compile(r"\$\s?(\d[\d,]*)(\.\d+)?|\b(v\d+\.\d+)\b", re.IGNORECASE)


def cited_policy_terms(text: str) -> list[str]:
    """Policy versions and dollar amounts written in a request, in a standard form."""
    terms: list[str] = []
    for whole, cents, version in _POLICY_TERM.findall(text):
        if version:
            term = version.lower()
        else:
            term = f"${int(whole.replace(',', '')):,}{cents}"   # "$3500" → "$3,500"
        if term not in terms:
            terms.append(term)
    return terms


def find_policy_conflict(mentions: dict[str, set[str]]) -> str | None:
    """
    mentions: term → statuses of the policy documents it belongs to
              (from HybridSearchStore.statuses_mentioning).
    Returns a message if any term exists only in superseded policy, else None.
    """
    stale = sorted(
        term for term, statuses in mentions.items()
        if "SUPERSEDED" in statuses and "ACTIVE" not in statuses
    )
    if not stale:
        return None
    return (
        f"Request cites {', '.join(stale)}, found only in superseded policy. "
        "The active policy applies instead."
    )


class CRAGGrader:
    """Grades retrieved chunks for relevance with a single LLM call."""

    def __init__(self, gateway: LLMGateway, settings) -> None:  # noqa: ANN001
        self._gw = gateway
        self.settings = settings

    async def grade(
        self, query: str, chunks: list[EvidenceChunk]
    ) -> tuple[RetrievalResult, int]:
        """
        Grade all chunks in one call. Returns (RetrievalResult, tokens_used).
        If the LLM fails or skips a chunk, that chunk is AMBIGUOUS (never CORRECT).
        """
        for chunk in chunks:
            chunk.crag_grade = CRAGGrade.AMBIGUOUS
        tokens = 0

        if chunks:
            listing = "\n\n".join(f"[{i + 1}] {c.content[:1500]}" for i, c in enumerate(chunks))
            prompt = GRADER_PROMPT.format(query=query, chunks=listing)
            try:
                answer, prompt_tokens, completion_tokens = await self._gw.complete(
                    model=self.settings.llm_tier_fast,
                    messages=[{"role": "user", "content": prompt}],
                )
                tokens = prompt_tokens + completion_tokens
                for line in str(answer).splitlines():
                    match = _GRADE.match(line)
                    if match and 1 <= int(match.group(1)) <= len(chunks):
                        chunks[int(match.group(1)) - 1].crag_grade = CRAGGrade(
                            match.group(2).upper()
                        )
            except Exception:  # noqa: S110
                pass   # LLM unavailable → every chunk stays AMBIGUOUS (conservative)

        result = RetrievalResult(query=query, chunks=chunks, top_grade=self._top_grade(chunks))
        return result, tokens

    def _top_grade(self, chunks: list[EvidenceChunk]) -> CRAGGrade | None:
        """Return the best grade found across all chunks."""
        if not chunks:
            return None
        grades = [c.crag_grade for c in chunks if c.crag_grade]
        if CRAGGrade.CORRECT in grades:
            return CRAGGrade.CORRECT
        if CRAGGrade.AMBIGUOUS in grades:
            return CRAGGrade.AMBIGUOUS
        return CRAGGrade.INCORRECT
