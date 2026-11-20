"""
Execution Reliability Score (ERS) calculator — Phase 6 implementation.

ERS is a deterministic 5-component weighted score (0.0 – 1.0).
It replaces opaque LLM confidence percentages with an auditable formula.

Formula:
    ERS = 0.25·S_ret + 0.25·S_tool + 0.20·S_det + 0.20·S_ground + 0.10·S_schema

Components:
    S_ret   (0.25) Retrieval quality: fraction of chunks with CRAG grade CORRECT
                   Penalized by -0.1 for each unresolved policy conflict
    S_tool  (0.25) Tool execution success rate: (successful - degraded×0.5) / planned
    S_det   (0.20) Deterministic check pass: 1.0 if all math + schema checks pass, else 0.0
    S_ground(0.20) Cross-family supported-claim ratio from GroundingVerifier
    S_schema(0.10) First-pass Pydantic validation: 1.0 if packet is valid on first attempt

OWASP ASI09 mitigation: Exposing all sub-scores alongside the composite prevents
reviewers from being misled by a high composite masking specific failures.

Scenario example:
- Degraded FX API (graceful fallback) → s_tool ≈ 0.75
- All other checks pass → ERS ≈ 0.94 (penalized from perfect 1.0)
- Scenario 3 (multiple faults) → ERS ≈ 0.84 (transparent penalty breakdown)
"""

from averon.schemas.decision import ERS


def calculate_ers(
    crag_correct_ratio: float,
    policy_conflicts: int,
    tool_success_rate: float,
    deterministic_pass: bool,
    supported_claim_ratio: float,
    schema_first_pass: bool,
) -> ERS:
    """
    Calculate the Execution Reliability Score from observable execution signals.
    All inputs are deterministically computed — no LLM involvement.
    """
    s_ret = max(0.0, crag_correct_ratio - 0.1 * policy_conflicts)
    s_tool = tool_success_rate
    s_det = 1.0 if deterministic_pass else 0.0
    s_ground = supported_claim_ratio
    s_schema = 1.0 if schema_first_pass else 0.0

    composite = (
        0.25 * s_ret
        + 0.25 * s_tool
        + 0.20 * s_det
        + 0.20 * s_ground
        + 0.10 * s_schema
    )

    return ERS(
        composite=round(min(1.0, max(0.0, composite)), 3),
        s_ret=round(min(1.0, max(0.0, s_ret)), 3),
        s_tool=round(min(1.0, max(0.0, s_tool)), 3),
        s_det=round(s_det, 3),
        s_ground=round(min(1.0, max(0.0, s_ground)), 3),
        s_schema=round(s_schema, 3),
    )
