"""TR submission validation shared by new and Agent edit; no storage side effects."""
import re

from flowgate.shared import commit_style

ERROR_CODE = "invalid_commit_message"
ERROR_DETAILS = {"reason": "tr_commit_message_invalid"}
ERROR_MESSAGE = (
    "TR commit_message is required: use one line of English (ASCII), "
    "at most 200 characters. Recommended format: type(scope): summary; "
    "e.g. fix(git): use fix/feat for TR approve subject."
)
_STYLED_PROBLEMS = {
    commit_style.EMPTY: "TR commit_message is required.",
    commit_style.SUBJECT_TOO_LONG:
        f"The first line of commit_message is longer than {commit_style.SUBJECT_MAX} characters.",
    commit_style.BODY_TOO_LONG: f"The body of commit_message is longer than {commit_style.BODY_MAX} characters.",
    commit_style.CONTROL_CHARACTER: "commit_message contains a control character.",
}


def validate(raw):
    # Preserve new submission's coercion and whitespace/length semantics.
    raw = str(raw or "")
    normalized = re.sub(r"\s+", " ", raw).strip()
    if (not normalized or not raw.isascii()
            or any(ch in raw for ch in "\r\n\v\f\x1c\x1d\x1e")
            or len(normalized) > 200):
        raise ValueError(ERROR_MESSAGE)
    return normalized


def validate_styled(raw):
    """A message written in the person's own style: only its size and characters are judged."""
    problem = commit_style.problem(raw)
    if problem:
        raise ValueError(_STYLED_PROBLEMS[problem])
    return commit_style.clean(raw)


def refusal_message(style, exc, locale=None):
    """What a refused submission is told: with a style, what was wrong and the style instead of the default format."""
    if not style:
        return ERROR_MESSAGE
    problem = str(exc) if str(exc) != ERROR_MESSAGE else _STYLED_PROBLEMS[commit_style.EMPTY]
    return f"{problem} Send commit_message written in the style below.\n\n{commit_style.section(style, locale)}"
