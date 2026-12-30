import json
from typing import Annotated

from langchain_core.tools import BaseTool, tool
from pydantic import Field

from app.rag.store import retrieve_knowledge


def build_knowledge_tool() -> BaseTool:
    @tool
    def search_business_knowledge(
        question: Annotated[str, Field(min_length=3, max_length=1000)],
    ) -> str:
        """Find approved policy/manual passages. Cite returned sources and do not invent missing facts."""
        evidence = retrieve_knowledge(question)
        if not evidence:
            return json.dumps({"found": False, "sources": []})
        return json.dumps({"found": True, "sources": evidence})

    return search_business_knowledge
