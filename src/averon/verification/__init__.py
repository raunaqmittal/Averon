"""
Verification pipeline — Phase 6 implementation.

Two-layer hallucination detection (never same-model self-checking):

Layer 1 — Deterministic Symbolic Verification (Python, zero LLM):
- deterministic.py: Math verification, budget sufficiency, citation-ID existence

Layer 2 — Cross-Family Grounding Verification (Gemini checks Groq output):
- grounding.py: Atomic claim decomposition + evidence-grounded verification

Reliability scoring:
- reliability_score.py: Decomposed ERS calculator (5-component weighted formula)

Research foundations:
- Same-model bias: Panickssery et al., NeurIPS 2024 (arXiv:2404.13076)
- Atomic claim verification: FActScore, Min et al., EMNLP 2023
- Reference-guided judging: MT-Bench, Zheng et al., NeurIPS 2023
"""
