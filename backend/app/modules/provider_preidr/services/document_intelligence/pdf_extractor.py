import pymupdf

from langchain_core.documents import Document


class PDFExtractor:

    def extract(
        self,
        file_bytes: bytes,
        document_id: str,
        source: str,
    ) -> list[Document]:

        # Step 1: Open the PDF directly from memory
        pdf = pymupdf.open(
            stream=file_bytes,
            filetype="pdf",
        )

        documents = []

        try:
            # Step 2: Extract text from each page
            for page_number, page in enumerate(pdf, start=1):

                page_text = page.get_text("text").strip()

                # Step 3: Create a LangChain Document for each page
                documents.append(
                    Document(
                        page_content=page_text,
                        metadata={
                            "document_id": document_id,
                            "source": source,
                            "page_number": page_number,
                            "format": "pdf",
                        },
                    )
                )

        finally:
            # Step 4: Release PDF resources
            pdf.close()

        return documents