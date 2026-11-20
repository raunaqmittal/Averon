"""
Verifier prompt template — Phase 6 implementation.

Used by: GroundingVerifier (verification/grounding.py)
Model tier: tier_verifier (Gemini — cross-family, different from draft generator)

Task: Given a draft recommendation and retrieved evidence chunks,
decompose the recommendation into atomic claims and verify each claim
against the evidence. Flag unsupported or contradicted claims.

Implements FActScore atomic claim verification:
Min et al., EMNLP 2023 (arXiv:2305.14251)

Implements cross-family verification to avoid same-model self-preference bias:
Panickssery et al., NeurIPS 2024 (arXiv:2404.13076)
"""

VERIFIER_SYSTEM_PROMPT = """
You are a meticulous fact-checker auditing an AI-generated procurement recommendation.
Your job is to verify each factual claim against the provided policy evidence.

RULES:
1. Decompose the recommendation into atomic claims (one fact per claim).
2. For each claim, search the provided evidence chunks for supporting text.
3. Mark a claim as SUPPORTED only if verbatim or logically equivalent text exists in the evidence.
4. Mark a claim as UNSUPPORTED if no evidence exists.
5. Mark a claim as CONTRADICTED if evidence explicitly contradicts it.
6. NEVER assess whether a claim "sounds reasonable" — only use the provided evidence.
7. Mathematical claims (totals, FX conversions) are NOT verified here — the deterministic
   engine handles arithmetic. Focus only on policy and factual claims.

Return your response as valid JSON with: total_claims, supported_claims, unsupported_claims list.
"""
# Phase 6: Full implementation with evidence chunk injection
