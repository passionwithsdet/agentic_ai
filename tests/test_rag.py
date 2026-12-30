
import os
from uuid import uuid4

import pytest
from langchain_core.embeddings import Embeddings
from langchain_postgres import PGVector
from sqlalchemy import create_engine, text

from app.rag import ingest
from app.tools.knowledge import build_knowledge_tool


class KeywordEmbeddings(Embeddings):
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        normalized = text.lower()
        return [
            float(normalized.count(keyword) + 1)
            for keyword in ("shipping", "refund", "warranty")
        ]


class CapturingVectorStore:
    def __init__(self):
        self.documents = {}

    def add_documents(self, documents, ids=None, **_kwargs):
        for document, document_id in zip(documents, ids, strict=True):
            self.documents[document_id] = document
        return ids


def test_knowledge_tool_returns_cited_document_evidence(monkeypatch):
    monkeypatch.setattr(
        "app.tools.knowledge.retrieve_knowledge",
        lambda _question: [
            {"source": "shipping.md", "content": "Standard delivery is estimated."}
        ],
    )
    tool = build_knowledge_tool()

    result = tool.invoke({"question": "standard shipping"})

    assert '"source": "shipping.md"' in result
    assert "Standard delivery is estimated." in result


def test_knowledge_ingestion_is_repeatable_with_stable_source_ids(tmp_path, monkeypatch):
    source = tmp_path / "returns.md"
    source.write_text("# Sample Returns\nUnused items may be returned.", encoding="utf-8")
    monkeypatch.setattr(ingest, "KNOWLEDGE_DIRECTORY", tmp_path)
    store = CapturingVectorStore()

    first_count = ingest.ingest_documents(store=store)
    first_ids = set(store.documents)
    second_count = ingest.ingest_documents(store=store)

    assert first_count == second_count == 1
    assert set(store.documents) == first_ids
    document = next(iter(store.documents.values()))
    assert document.metadata["source"] == "returns.md"


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="pgvector integration test requires the dedicated PostgreSQL test database",
)
def test_knowledge_ingestion_is_repeatable_and_keeps_source_metadata(tmp_path, monkeypatch):
    extension_engine = create_engine(os.environ["TEST_DATABASE_URL"])
    try:
        with extension_engine.connect() as connection:
            vector_available = connection.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_available_extensions "
                    "WHERE name = 'vector')"
                )
            )
    finally:
        extension_engine.dispose()
    if not vector_available:
        pytest.skip("PostgreSQL server does not have pgvector installed")

    source = tmp_path / "shipping.md"
    source.write_text(
        "# Sample Shipping\nStandard shipping delivery estimate is three days.",
        encoding="utf-8",
    )
    monkeypatch.setattr(ingest, "KNOWLEDGE_DIRECTORY", tmp_path)
    store = PGVector(
        embeddings=KeywordEmbeddings(),
        connection=os.environ["TEST_DATABASE_URL"],
        collection_name=f"agent_test_{uuid4().hex}",
        use_jsonb=True,
        create_extension=True,
    )
    try:
        first_count = ingest.ingest_documents(store=store)
        second_count = ingest.ingest_documents(store=store)
        matches = store.similarity_search("shipping delivery estimate", k=1)

        assert first_count == second_count == 1
        assert matches[0].metadata["source"] == "shipping.md"
        assert "delivery estimate" in matches[0].page_content
    finally:
        store.delete_collection()
