"""
RAG pipeline — Phase 1 implementation.

Provides hybrid dense+lexical retrieval with CRAG grading:
- parser.py:   PyMuPDF4LLM document parsing (PDF/MD/DOCX/CSV)
- chunker.py:  Section-aware text chunking
- embedder.py: Gemini Embedding API + FastEmbed interface (EmbeddingProvider)
- store.py:    PostgreSQL pgvector HNSW + tsvector GIN, SQL RRF hybrid search
- crag.py:     CRAG 3-way grader (CORRECT/AMBIGUOUS/INCORRECT) + temporal conflict detection

Research foundations:
- Hybrid search: BEIR benchmark (Thakur et al., NeurIPS 2021)
- Context placement: Lost in the Middle (Liu et al., TACL 2024)
- Corrective RAG: Yan et al., arXiv:2401.15884
"""
