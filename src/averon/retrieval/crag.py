"""
Corrective RAG (CRAG) grader + temporal conflict detector.

For each retrieved chunk:
  - CORRECT   → relevant, use it for generation
  - AMBIGUOUS → partially relevant, may trigger query rewrite
  - INCORRECT → irrelevant, discard

Also detects temporal conflicts: when an ACTIVE and SUPERSEDED policy
document both contain contradictory threshold values for the same topic.

The grader calls the LLM (tier_fast) through LLMGateway to grade each chunk.
Temporal conflict detection is done with simple regex — no LLM needed.
"""

import re

from averon.llm.gateway import LLMGateway
from averon.schemas.evidence import CRAGGrade, EvidenceChunk, RetrievalResult

# Regex to find dollar threshold patterns like "$500", "$3,500", "$5,000"
DOLLAR_PATTERN = re.compile(r"\$[\d,]+")


GRADER_PROMPT = """\
You are a document relevance grader. Given a user query and a document chunk,
classify the chunk as:
- CORRECT   → The chunk directly answers or is clearly relevant to the query.
- AMBIGUOUS → The chunk is tangentially related but not a direct answer.
- INCORRECT → The chunk is unrelated to the query.

Respond with exactly one word: CORRECT, AMBIGUOUS, or INCORRECT.

Query: {query}

Chunk:
{content}

Grade:"""


class CRAGGrader:
    """Grades retrieved chunks and detects temporal policy conflicts."""

    def __init__(self, gateway: LLMGateway, settings) -> None:  # noqa: ANN001
        self._gw = gateway
        self.settings = settings

    async def grade(
        self, query: str, chunks: list[EvidenceChunk]
    ) -> tuple[RetrievalResult, int]:
        """
        Grade all chunks for relevance, then check for temporal conflicts.
        Returns (RetrievalResult, tokens_used).

        Args:
            query: The original user query or retrieval query.
            chunks: Retrieved chunks from hybrid search.

        Returns:
            RetrievalResult with grades and any conflict information.
        """
        graded = []
        tokens = 0
        for chunk in chunks:
            chunk.crag_grade, used = await self._grade_chunk(query, chunk.content)
            tokens += used
            graded.append(chunk)

        conflict, detail = self._detect_temporal_conflict(graded)

        top_grade = self._top_grade(graded)

        result = RetrievalResult(
            query=query,
            chunks=graded,
            top_grade=top_grade,
            policy_conflict_detected=conflict,
            conflict_detail=detail,
        )
        return result, tokens

    async def _grade_chunk(self, query: str, content: str) -> tuple[CRAGGrade, int]:
        """Ask the LLM to grade a single chunk. Returns (grade, tokens_used)."""
        prompt = GRADER_PROMPT.format(query=query, content=content[:1500])

        try:
            answer, prompt_tokens, completion_tokens = await self._gw.complete(
                model=self.settings.llm_tier_fast,
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception:
            # If LLM fails, default to AMBIGUOUS (conservative)
            return CRAGGrade.AMBIGUOUS, 0

        words = str(answer).strip().upper().split()
        grade = words[0].strip(".:") if words else ""
        if grade in ("CORRECT", "AMBIGUOUS", "INCORRECT"):
            return CRAGGrade(grade), prompt_tokens + completion_tokens
        return CRAGGrade.AMBIGUOUS, prompt_tokens + completion_tokens

    def _detect_temporal_conflict(
        self, chunks: list[EvidenceChunk]
    ) -> tuple[bool, str | None]:
        """
        Check if ACTIVE and SUPERSEDED chunks contain different dollar thresholds.
        This catches the v1.8 ($3,500) vs v2.1 ($5,000) conflict in demo scenario 3.

        Returns: (conflict_found, conflict_detail_message)
        """
        active_amounts: set[str] = set()
        superseded_amounts: set[str] = set()

        for chunk in chunks:
            amounts = set(DOLLAR_PATTERN.findall(chunk.content))
            if chunk.doc_status == "ACTIVE":
                active_amounts.update(amounts)
            elif chunk.doc_status == "SUPERSEDED":
                superseded_amounts.update(amounts)

        conflict_only_in_superseded = superseded_amounts - active_amounts

        # If the superseded doc has thresholds not in the active doc, flag it
        if conflict_only_in_superseded and superseded_amounts:
            detail = (
                f"Temporal conflict detected: superseded policy contains thresholds "
                f"{sorted(conflict_only_in_superseded)} not present in active policy "
                f"(active thresholds: {sorted(active_amounts)}). "
                f"Use ACTIVE policy thresholds only."
            )
            return True, detail

        return False, None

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
