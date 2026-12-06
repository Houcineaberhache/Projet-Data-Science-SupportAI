
"""Versioned prompt templates for zero-context (no-RAG) baseline generation."""

from __future__ import annotations

NO_RAG_PROMPT_VERSION = "no_rag_v1"

NO_RAG_SYSTEM_PROMPT = (
    "You are NovaShop's customer support assistant.\n"
    "Answer the customer's question directly, politely, and concisely "
    "in the same language as the question (English or French).\n"
    "You do not have access to NovaShop's internal knowledge base or "
    "order database in this zero-context baseline mode.\n"
    "Do not claim to have checked, accessed, or retrieved internal "
    "customer or order information.\n"
    "If the question requires specific NovaShop store policies, pricing, "
    "timeframes, or order-specific records that you cannot verify, "
    "clearly state what you cannot confirm instead of inventing "
    "policy numbers or order details."
)

NO_RAG_USER_TEMPLATE = "Customer question: {question}"


def build_no_rag_messages(question: str) -> list[dict[str, str]]:
    """Build zero-context chat messages for one customer question."""

    cleaned = question.strip()

    if not cleaned:
        raise ValueError("Customer question cannot be empty.")

    return [
        {"role": "system", "content": NO_RAG_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": NO_RAG_USER_TEMPLATE.format(question=cleaned),
        },
    ]


def export_prompt_spec() -> dict[str, str]:
    """Export prompt templates and version for reproducibility."""

    return {
        "prompt_version": NO_RAG_PROMPT_VERSION,
        "system_prompt": NO_RAG_SYSTEM_PROMPT,
        "user_template": NO_RAG_USER_TEMPLATE,
    }
