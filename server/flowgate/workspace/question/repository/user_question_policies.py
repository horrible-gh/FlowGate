"""The saved question policy of a user: since flowgate.v02test.0057 F57-4 the ``qa`` section of the per-section
policies (``user_policy_sections``). This module keeps its old shape (``{body, updated_at}``) for the question
policy API and every caller written before the sections existed. Empty means use the existing defaults."""
from flowgate.workspace.question.repository import user_policy_sections as sections

MAX_CHARS = sections.MAX_CHARS


def get(user_id):
    row = sections.get(user_id, "qa")
    return {"body": row["body"], "updated_at": row["updated_at"]}


def save(user_id, body):
    if not isinstance(body, str) or len(body) > MAX_CHARS:
        raise ValueError("question_policy_too_long")
    sections.save(user_id, "qa", body=body)
    return get(user_id)
