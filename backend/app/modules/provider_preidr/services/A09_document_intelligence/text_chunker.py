"""Text chunker supporting RecursiveCharacterTextSplitter with pure Python fallback."""

from __future__ import annotations

from langchain_core.documents import Document

try:
    from langchain_text_splitters import RecursiveCharacterTextSplitter
    _HAVE_LANGCHAIN_SPLITTER = True
except ImportError:
    _HAVE_LANGCHAIN_SPLITTER = False


class TextChunker:

    def __init__(
        self,
        chunk_size: int = 1000,
        chunk_overlap: int = 150,
    ):
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        if _HAVE_LANGCHAIN_SPLITTER:
            self.splitter = RecursiveCharacterTextSplitter(
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
                separators=["\n\n", "\n", ". ", " ", ""],
                length_function=len,
            )
        else:
            self.splitter = None

    def _split_text_fallback(self, text: str) -> list[str]:
        if not text:
            return []
        chunks: list[str] = []
        start = 0
        step = max(1, self.chunk_size - self.chunk_overlap)
        while start < len(text):
            end = min(len(text), start + self.chunk_size)
            chunks.append(text[start:end])
            if end >= len(text):
                break
            start += step
        return chunks

    def chunk_documents(
        self,
        documents: list[Document],
    ) -> list[Document]:
        if self.splitter is not None:
            chunks = self.splitter.split_documents(documents)
        else:
            chunks: list[Document] = []
            for doc in documents:
                pieces = self._split_text_fallback(doc.page_content)
                for piece in pieces:
                    chunks.append(
                        Document(
                            page_content=piece,
                            metadata=dict(doc.metadata),
                        )
                    )

        # Add a unique sequence number to each chunk
        for index, chunk in enumerate(chunks, start=1):
            chunk.metadata["chunk_index"] = index

        return chunks
