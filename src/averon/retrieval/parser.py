"""
Document parser — converts enterprise documents to plain text.
Supports: .md (markdown), .pdf (via pymupdf4llm), .docx (via python-docx), .csv
"""

import csv
import io
from pathlib import Path


class DocumentParser:
    """Parses a file and returns its plain text content."""

    def parse(self, file_path: str | Path) -> str:
        """
        Read a document and return its text.
        Dispatches to the right parser based on file extension.
        """
        path = Path(file_path)
        ext = path.suffix.lower()

        if ext == ".md":
            return self._parse_markdown(path)
        elif ext == ".pdf":
            return self._parse_pdf(path)
        elif ext == ".docx":
            return self._parse_docx(path)
        elif ext == ".csv":
            return self._parse_csv(path)
        else:
            raise ValueError(f"Unsupported file type: {ext}")

    def _parse_markdown(self, path: Path) -> str:
        """Markdown files are plain text — just read them."""
        return path.read_text(encoding="utf-8")

    def _parse_pdf(self, path: Path) -> str:
        """Use pymupdf4llm to convert PDF pages to markdown-style text."""
        try:
            import pymupdf4llm  # type: ignore[import]
            return pymupdf4llm.to_markdown(str(path))
        except ImportError as e:
            raise ImportError(
                "pymupdf4llm is required for PDF parsing. "
                "Run: uv add pymupdf4llm"
            ) from e

    def _parse_docx(self, path: Path) -> str:
        """Use python-docx to extract paragraph text from Word documents."""
        try:
            import docx  # type: ignore[import]
            doc = docx.Document(str(path))
            return "\n".join(para.text for para in doc.paragraphs if para.text.strip())
        except ImportError as e:
            raise ImportError(
                "python-docx is required for DOCX parsing. "
                "Run: uv add python-docx"
            ) from e

    def _parse_csv(self, path: Path) -> str:
        """Convert CSV to a readable text table."""
        text = io.StringIO()
        with open(path, encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            headers = reader.fieldnames or []
            text.write(", ".join(headers) + "\n")
            for row in reader:
                text.write(", ".join(str(row.get(h, "")) for h in headers) + "\n")
        return text.getvalue()
