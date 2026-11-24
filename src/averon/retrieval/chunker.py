"""
Section-aware text chunker.

Splits documents at ## headings first, then further splits large sections
into overlapping chunks of max 400 tokens with 50-token overlap.

Token counting uses a simple word-based approximation (1 token ≈ 0.75 words)
to avoid loading a full tokenizer just for chunking.
"""

import re
from dataclasses import dataclass, field

# Rough approximation: 1 token ≈ 0.75 words (conservative for English prose)
WORDS_PER_TOKEN = 0.75
MAX_TOKENS = 400
OVERLAP_TOKENS = 50


@dataclass
class Chunk:
    """A single text chunk with its source section metadata."""
    content: str
    chunk_index: int
    section_heading: str | None = None
    page_num: int | None = None
    metadata: dict = field(default_factory=dict)


def _word_count_to_tokens(word_count: int) -> int:
    return int(word_count / WORDS_PER_TOKEN)


def _tokens_to_words(token_count: int) -> int:
    return int(token_count * WORDS_PER_TOKEN)


class TextChunker:
    """
    Splits document text into chunks for vector embedding.

    Strategy:
    1. Split on ## headings to respect document sections.
    2. If a section is still too long, split it into overlapping word windows.
    """

    def __init__(
        self,
        max_tokens: int = MAX_TOKENS,
        overlap_tokens: int = OVERLAP_TOKENS,
    ):
        self.max_words = _tokens_to_words(max_tokens)
        self.overlap_words = _tokens_to_words(overlap_tokens)

    def chunk(self, text: str, source_file: str = "") -> list[Chunk]:
        """
        Chunk a document's text into a list of Chunk objects.

        Args:
            text: Full document text (markdown or plain text).
            source_file: Original filename, stored in metadata.

        Returns:
            List of Chunk objects, in document order.
        """
        sections = self._split_by_heading(text)
        chunks: list[Chunk] = []
        chunk_index = 0

        for heading, section_text in sections:
            section_chunks = self._split_section(section_text, heading)
            for content in section_chunks:
                chunks.append(Chunk(
                    content=content.strip(),
                    chunk_index=chunk_index,
                    section_heading=heading,
                    metadata={"source_file": source_file},
                ))
                chunk_index += 1

        return chunks

    def _split_by_heading(self, text: str) -> list[tuple[str | None, str]]:
        """
        Split text on ## or # headings.
        Returns list of (heading, text_under_heading) pairs.
        """
        # Match lines starting with one or two # characters
        pattern = re.compile(r"^(#{1,2} .+)$", re.MULTILINE)
        parts = pattern.split(text)

        sections: list[tuple[str | None, str]] = []

        # parts[0] is text before the first heading (if any)
        if parts[0].strip():
            sections.append((None, parts[0]))

        # Remaining parts alternate: heading, text, heading, text, ...
        i = 1
        while i < len(parts) - 1:
            heading = parts[i].lstrip("#").strip()
            body = parts[i + 1]
            if body.strip():
                sections.append((heading, body))
            i += 2

        return sections

    def _split_section(self, text: str, heading: str | None) -> list[str]:
        """
        Split a section into word-window chunks with overlap.
        If the section fits in one chunk, return it as-is.
        """
        words = text.split()

        if len(words) <= self.max_words:
            # Prepend heading so each chunk is self-contained
            prefix = f"{heading}\n\n" if heading else ""
            return [prefix + text]

        chunks = []
        start = 0
        prefix = f"{heading}\n\n" if heading else ""

        while start < len(words):
            end = start + self.max_words
            window = words[start:end]
            chunk_text = prefix + " ".join(window)
            chunks.append(chunk_text)

            if end >= len(words):
                break

            # Move forward by (max_words - overlap_words) so chunks overlap
            start += self.max_words - self.overlap_words

        return chunks
