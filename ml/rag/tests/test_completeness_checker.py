
"""Unit tests for RAG answer completeness checking."""

import json

import pytest

from ml.rag.completeness_checker import (
    CompletenessChecker,
    CompletenessStatus,
)


class FakeLLMResponse:
    def __init__(self, answer: str):
        self.answer = answer


class FakeLLMClient:
    def __init__(self, response: dict):
        self.response = json.dumps(response, ensure_ascii=False)
        self.last_messages = None

    def generate(self, messages, settings=None):
        self.last_messages = messages
        return FakeLLMResponse(self.response)


SOURCE = (
    "Le client dispose de 14 jours calendaires à compter de la réception "
    "du colis. Le jour de réception est le jour 0. "
    "Si le quatorzième jour tombe un dimanche ou un jour férié, "
    "le délai est prolongé jusqu'au prochain jour ouvré."
)


def make_checker(response: dict) -> CompletenessChecker:
    return CompletenessChecker(
        llm_client=FakeLLMClient(response),
    )


def test_complete_answer_is_accepted():
    checker = make_checker({
        "status": "complete",
        "explanation": "Les conditions importantes sont présentes.",
        "missing_elements": [],
    })

    result = checker.check(
        question="Quel est le délai de retour ?",
        answer=(
            "Le délai est de 14 jours calendaires à compter de la réception. "
            "Le jour de réception est le jour 0. "
            "Une échéance un dimanche ou jour férié est reportée "
            "au prochain jour ouvré."
        ),
        sources=[SOURCE],
    )

    assert result.status == CompletenessStatus.COMPLETE
    assert result.missing_elements == []


def test_missing_starting_event_is_detected():
    checker = make_checker({
        "status": "incomplete",
        "explanation": "Le point de départ est absent.",
        "missing_elements": ["Le délai commence à la réception du colis."],
    })

    result = checker.check(
        question="Quel est le délai de retour ?",
        answer="Le délai de retour est de 14 jours calendaires.",
        sources=[SOURCE],
    )

    assert result.status == CompletenessStatus.INCOMPLETE
    assert result.missing_elements


def test_missing_day_counting_rule_is_detected():
    checker = make_checker({
        "status": "incomplete",
        "explanation": "La règle de comptage est absente.",
        "missing_elements": ["Le jour de réception correspond au jour 0."],
    })

    result = checker.check(
        question="Quel est le délai de retour ?",
        answer="Le délai est de 14 jours à compter de la réception.",
        sources=[SOURCE],
    )

    assert result.status == CompletenessStatus.INCOMPLETE


def test_missing_deadline_extension_is_detected():
    checker = make_checker({
        "status": "incomplete",
        "explanation": "L'exception relative aux jours fériés est absente.",
        "missing_elements": [
            "Report au prochain jour ouvré si l'échéance tombe un dimanche ou jour férié."
        ],
    })

    result = checker.check(
        question="Quel est le délai de retour ?",
        answer="Le délai est de 14 jours calendaires à compter de la réception.",
        sources=[SOURCE],
    )

    assert result.status == CompletenessStatus.INCOMPLETE


def test_irrelevant_conditions_are_not_required():
    checker = make_checker({
        "status": "complete",
        "explanation": "Les éléments pertinents pour la question sont présents.",
        "missing_elements": [],
    })

    result = checker.check(
        question="Combien de jours dure le délai de retour ?",
        answer="Le délai est de 14 jours calendaires.",
        sources=[SOURCE],
    )

    assert result.status == CompletenessStatus.COMPLETE


def test_empty_sources_are_not_considered_complete():
    checker = make_checker({
        "status": "incomplete",
        "explanation": "Aucune source disponible.",
        "missing_elements": [],
    })

    result = checker.check(
        question="Quel est le délai de retour ?",
        answer="Le délai est de 14 jours.",
        sources=[],
    )

    assert result.status == CompletenessStatus.INCOMPLETE
