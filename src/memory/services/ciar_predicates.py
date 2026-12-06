"""Canonical predicate names for CIAR revision linking.

Revision scope matches on subject + predicate (+ condition). The LLM chooses
predicates free-form, so equivalent facts ("salary" vs "monthly_income") would
otherwise fail to supersede each other. This module maps known synonyms to one
canonical name. It is an exact-match lookup only: no fuzzy or semantic matching.

Scope limits: ``job`` and ``employer`` stay separate predicates on purpose. A
job change that also changes employer is out of scope for this mapping and is
not linked by it.
"""

from __future__ import annotations

_GROUPS: dict[str, tuple[str, ...]] = {
    "current_job": ("current_job", "job", "job_title", "role", "position", "occupation", "title"),
    "employer": ("employer", "company", "company_name", "workplace", "organization"),
    "employment_status": ("employment_status", "work_status", "employment"),
    "monthly_income": ("monthly_income", "income", "salary", "monthly_salary", "pay", "earnings"),
    "physical_health": ("physical_health", "physical_health_status", "health_status",
                        "physical_condition", "health"),
    "mental_health": ("mental_health", "mental_health_status"),
    "residence": ("residence", "location", "city", "home", "lives_in", "current_city"),
    "relationship_status": ("relationship_status", "marital_status"),
}

CANONICAL_PREDICATES: dict[str, str] = {
    synonym: canonical for canonical, synonyms in _GROUPS.items() for synonym in synonyms
}


def canonical_predicate(predicate: str) -> str:
    """Return the canonical name for an exact (case-insensitive) synonym, else the input unchanged."""
    key = predicate.lower()
    return CANONICAL_PREDICATES.get(key, predicate)
