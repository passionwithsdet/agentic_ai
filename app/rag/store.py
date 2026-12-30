import logging
import os
from functools import lru_cache

from langchain_openai import OpenAIEmbeddings
from langchain_postgres import PGVector

from app.database import DATABASE_URL


logger = logging.getLogger(__name__)
COLLECTION_NAME = "commerce_knowledge"


@lru_cache(maxsize=1)
def get_vector_store() -> PGVector:
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY is required for knowledge retrieval")
    embeddings = OpenAIEmbeddings(
        model=os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
    )
    return PGVector(
        embeddings=embeddings,
        connection=DATABASE_URL,
        collection_name=COLLECTION_NAME,
        use_jsonb=True,
        create_extension=True,
    )


def retrieve_knowledge(question: str, *, limit: int = 4) -> list[dict[str, str]]:
    documents = get_vector_store().similarity_search(question, k=limit)
    evidence = [
        {
            "source": str(document.metadata.get("source", "unknown")),
            "content": document.page_content,
        }
        for document in documents
    ]
    logger.info(
        "knowledge retrieval completed",
        extra={
            "event": "knowledge_retrieval",
            "result": "evidence_found" if evidence else "no_evidence",
            "item_count": len(evidence),
        },
    )
    return evidence
