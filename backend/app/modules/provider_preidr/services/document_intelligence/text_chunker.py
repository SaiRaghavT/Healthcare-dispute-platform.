from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_core.documents import Document


class TextChunker:

    def __init__(
        self,
        chunk_size: int = 1000,
        chunk_overlap: int = 150,
    ):
        self.splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            separators=["\n\n", "\n", ". ", " ", ""],
            length_function=len,
        )

    def chunk_documents(
        self,
        documents: list[Document],
    ) -> list[Document]:

        chunks = self.splitter.split_documents(documents)

        # Add a unique sequence number to each chunk
        for index, chunk in enumerate(chunks, start=1):
            chunk.metadata["chunk_index"] = index

        return chunks