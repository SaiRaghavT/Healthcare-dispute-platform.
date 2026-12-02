"""Extract Word document text without assigning layout-dependent page numbers."""

import io
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from langchain_core.documents import Document

DOC_MIME = "application/msword"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MAX_DOCX_XML_BYTES = 8 * 1024 * 1024
WORD_NAMESPACES = (
    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}",
    "{http://purl.oclc.org/ooxml/wordprocessingml/main}",
)


class WordExtractionError(ValueError):
    """An actionable Word extraction error safe to show to the analyst."""


class _WordTreeBuilder(ElementTree.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise WordExtractionError("Word XML with a document type declaration is unsupported.")


def _docx_text(file_bytes: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as archive:
            with archive.open("word/document.xml") as part:
                payload = part.read(MAX_DOCX_XML_BYTES + 1)
        if len(payload) > MAX_DOCX_XML_BYTES:
            raise WordExtractionError("The Word document text exceeds the extraction limit.")
        root = ElementTree.fromstring(
            payload, parser=ElementTree.XMLParser(target=_WordTreeBuilder())
        )
    except (KeyError, RuntimeError, zipfile.BadZipFile, ElementTree.ParseError) as error:
        raise WordExtractionError("The DOCX file could not be read.") from error

    for namespace in WORD_NAMESPACES:
        body = root.find(namespace + "body")
        if body is not None:
            return "\n".join(
                "".join(node.text or "" for node in paragraph.iter(namespace + "t"))
                for paragraph in body.iter(namespace + "p")
            )
    raise WordExtractionError("The DOCX file does not contain a Word document body.")


def _legacy_doc_text(file_bytes: bytes) -> str:
    executable = shutil.which("antiword")
    if executable is None:
        raise WordExtractionError("Legacy DOC extraction requires Antiword on the backend host.")
    with tempfile.TemporaryDirectory(prefix="preidr-word-") as directory:
        path = Path(directory) / "document.doc"
        path.write_bytes(file_bytes)
        try:
            result = subprocess.run(
                [executable, "-m", "UTF-8.txt", "-w", "0", str(path)],
                capture_output=True,
                check=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise WordExtractionError("The legacy DOC file could not be read.") from error
    return result.stdout.decode("utf-8", errors="replace")


def extract_word(document: dict) -> list[Document]:
    is_legacy = document["mime_type"] == DOC_MIME
    extract = _legacy_doc_text if is_legacy else _docx_text
    text = extract(document["file_bytes"]).strip()
    if not text:
        raise WordExtractionError("The Word document contains no extractable text.")
    return [Document(
        page_content=text,
        metadata={
            "document_id": document["document_id"],
            "source": document["filename"],
            "page_number": 1,
            "format": "doc" if is_legacy else "docx",
        },
    )]
