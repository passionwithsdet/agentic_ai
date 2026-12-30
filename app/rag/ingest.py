import hashlib
import logging
import os
import uuid
from pathlib import Path

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_core.vectorstores import VectorStore

from app.rag.store import COLLECTION_NAME, get_vector_store


logger = logging.getLogger(__name__)
KNOWLEDGE_DIRECTORY = Path(__file__).resolve().parents[2] / "knowledge"


def ingest_documents(*, store: VectorStore | None = None) -> int:
    if store is None and not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY is required to ingest knowledge documents")

    documents = []
    for path in sorted(KNOWLEDGE_DIRECTORY.glob("*.md")):
        document = Document(
            page_content=path.read_text(encoding="utf-8"),
            metadata={"source": path.name},
        )
        chunks = RecursiveCharacterTextSplitter(
            chunk_size=700,
            chunk_overlap=100,
        ).split_documents([document])
        for chunk_index, chunk in enumerate(chunks):
            chunk.metadata["chunk_index"] = chunk_index
            documents.append(chunk)
    if not documents:
        raise RuntimeError(f"No knowledge documents found in {KNOWLEDGE_DIRECTORY}")

    ids = []
    for document in documents:
        digest = hashlib.sha256(
            f"{document.metadata['source']}:{document.metadata['chunk_index']}:"
            f"{document.page_content}".encode()
        ).hexdigest()
        ids.append(str(uuid.UUID(digest[:32])))
    target_store = store or get_vector_store()
    target_store.add_documents(documents, ids=ids)
    logger.info(
        "knowledge documents indexed",
        extra={
            "event": "knowledge_ingestion",
            "result": "completed",
            "item_count": len(documents),
        },
    )
    return len(documents)


if __name__ == "__main__":
    count = ingest_documents()
    print(f"Indexed {count} chunks in {COLLECTION_NAME}.")
