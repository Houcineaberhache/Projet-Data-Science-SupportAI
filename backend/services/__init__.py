"""Service clients for external ML/NLP services."""
from services.mcp_client import search_documents
from services.nlp_client import classify_intent
from services.rag_client import generate_rag_answer
from services.retrieval_client import (
    delete_indexed_document,
    index_document,
    retrieve_documents,
)

__all__ = [
    "classify_intent",
    "delete_indexed_document",
    "generate_rag_answer",
    "index_document",
    "retrieve_documents",
    "search_documents",
]
