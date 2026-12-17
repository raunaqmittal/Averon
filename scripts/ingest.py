#!/usr/bin/env python3
"""
Document ingestion script — parses, chunks, embeds, and stores policy docs.

Usage:
    uv run python scripts/ingest.py                        # ingest all files in data/policies/
    uv run python scripts/ingest.py --file data/policies/procurement_policy_v2.1.md

Requires:
    - NEON_DATABASE_URL set in .env (direct connection for ingestion)
    - GEMINI_API_KEY set in .env
    - Migrations already run: uv run python scripts/migrate.py
"""

import argparse
import asyncio
import hashlib
import sys
from pathlib import Path

# Add src/ to path so we can import averon
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from averon.config import get_settings
from averon.db.pool import close_pool, create_pool
from averon.retrieval.chunker import TextChunker
from averon.retrieval.embedder import GeminiEmbeddingProvider
from averon.retrieval.parser import DocumentParser
from averon.retrieval.store import HybridSearchStore

# Maps filename → (doc_key, title, doc_type, version, status, effective_date)
DOCUMENT_REGISTRY: dict[str, tuple] = {
    "procurement_policy_v2.1.md": (
        "procurement_policy", "Procurement Policy v2.1",
        "POLICY", "v2.1", "ACTIVE", "2025-01-01",
    ),
    "procurement_policy_v1.8.md": (
        "procurement_policy", "Procurement Policy v1.8",
        "POLICY", "v1.8", "SUPERSEDED", "2023-06-01",
    ),
    "it_saas_checklist.md": (
        "it_saas_checklist", "IT Security Checklist for SaaS",
        "CHECKLIST", "v1.3", "ACTIVE", "2024-03-01",
    ),
    "preferred_vendors.csv": (
        "preferred_vendors", "Preferred Vendor List",
        "VENDOR_LIST", "v1.0", "ACTIVE", "2025-01-01",
    ),
    "hardware_cap_schedule.md": (
        "hardware_cap_schedule", "Hardware & Equipment Cap Schedule",
        "CAP_SCHEDULE", "v2.0", "ACTIVE", "2025-01-01",
    ),
    "budget_guide.md": (
        "budget_guide", "Cost Center & Budget Management Guide",
        "POLICY", "v2.1", "ACTIVE", "2026-01-01",
    ),
}


def file_hash(path: Path) -> str:
    """Compute SHA-256 hash of a file for change detection."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def ingest_file(
    file_path: Path,
    parser: DocumentParser,
    chunker: TextChunker,
    embedder: GeminiEmbeddingProvider,
    store: HybridSearchStore,
) -> None:
    """Parse, chunk, embed, and store one document."""
    name = file_path.name

    if name not in DOCUMENT_REGISTRY:
        print(f"  ⚠ Unknown file '{name}' — not in DOCUMENT_REGISTRY, skipping.")
        return

    doc_key, title, doc_type, version, status, effective_date = DOCUMENT_REGISTRY[name]
    source_hash = file_hash(file_path)

    print(f"  → Parsing '{name}' ...")
    text = parser.parse(file_path)

    print(f"  → Chunking (len={len(text)} chars) ...")
    chunks = chunker.chunk(text, source_file=name)
    print(f"     {len(chunks)} chunks created")

    print("  → Upserting document record ...")
    doc_id = await store.upsert_document(
        doc_key=doc_key,
        title=title,
        doc_type=doc_type,
        version=version,
        status=status,
        effective_date=effective_date,
        source_hash=source_hash,
        file_path=str(file_path),
    )
    print(f"     document_id = {doc_id}")

    print(f"  → Embedding {len(chunks)} chunks ...")
    texts = [c.content for c in chunks]
    embeddings = await embedder.embed(texts)
    print(f"     {len(embeddings)} embeddings returned")

    print("  → Storing chunks ...")
    for chunk, embedding in zip(chunks, embeddings, strict=False):
        await store.upsert_chunk(
            document_id=doc_id,
            chunk_index=chunk.chunk_index,
            content=chunk.content,
            embedding=embedding,
            section_heading=chunk.section_heading,
            page_num=chunk.page_num,
            metadata=chunk.metadata,
        )
    await store.delete_chunks_from(doc_id, len(chunks))

    print(f"  ✓ Done: {len(chunks)} chunks stored for '{title}' ({status})")


async def main(files: list[Path]) -> None:
    settings = get_settings()

    if not settings.gemini_api_key:
        print("ERROR: GEMINI_API_KEY not set in .env")
        sys.exit(1)

    print("Initializing database pool ...")
    await create_pool()

    parser = DocumentParser()
    chunker = TextChunker()
    embedder = GeminiEmbeddingProvider(api_key=settings.gemini_api_key)
    store = HybridSearchStore()

    print(f"\nIngesting {len(files)} file(s):\n")
    for file_path in files:
        print(f"[{file_path.name}]")
        await ingest_file(file_path, parser, chunker, embedder, store)
        print()

    await close_pool()
    print("All done! ✓")


if __name__ == "__main__":
    arg_parser = argparse.ArgumentParser(description="Ingest policy documents into Averon.")
    arg_parser.add_argument(
        "--file", type=Path, help="Single file to ingest (default: all files in data/policies/)"
    )
    arg_parser.add_argument(
        "--dir", type=Path, default=Path("data/policies"),
        help="Directory to ingest (default: data/policies/)"
    )
    args = arg_parser.parse_args()

    if args.file:
        files = [args.file]
    else:
        policies_dir = Path(__file__).parent.parent / args.dir
        files = sorted(policies_dir.glob("*"))
        files = [f for f in files if f.suffix in (".md", ".pdf", ".docx", ".csv")]

    if not files:
        print("No files found to ingest.")
        sys.exit(1)

    # psycopg's async driver needs the selector loop on Windows
    asyncio.run(main(files), loop_factory=asyncio.SelectorEventLoop)
