"""
Intent extraction and DAG planning — Phase 4 implementation.

- extractor.py:    IntentExtractor — classifies intent, extracts entities, detects missing fields
- dag_planner.py:  DAGPlanner — generates ExecutionPlan DAG with explicit dependencies

Research foundations:
- Plan-and-Solve prompting: Wang et al., ACL 2023 (arXiv:2305.04091)
- LLMCompiler parallel DAG: Kim et al., ICML 2024 (arXiv:2312.04511)
- Missing parameter detection: BFCL v3/v4 Missing Parameters category
"""
