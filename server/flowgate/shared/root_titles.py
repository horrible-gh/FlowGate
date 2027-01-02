"""Default titles of a workflow root document (R / B) and their change on a root conversion.

The lowest layer holds them because both the document lines of a card and the root conversion need
them. Pure: this module imports nothing.
"""
# (requirement, bug) per locale: the stored document title, not a screen wording.
REQUIREMENT_TITLES = {
    "ko": ("요구사항", "버그"),
    "ja": ("要件", "バグレポート"),
    "en": ("Requirement", "Bug"),
}
TITLE_MAX_LEN = 100
_TYPE_INDEX = {"R": 0, "B": 1}
_SEPARATOR = " · "


def converted_title(title, old_type, new_type):
    """``title`` of a root converted from ``old_type`` to ``new_type``.

    A default name of the old type becomes the new type's name in the same language, which the title
    itself tells. In ``<label> · <default name>`` only the last part changes, and the label is cut when
    the result would pass ``TITLE_MAX_LEN``. Every other title is a person's and is returned as it is.
    Matching is exact: another case or spacing is a person's text.
    """
    if not title or old_type == new_type or old_type not in _TYPE_INDEX or new_type not in _TYPE_INDEX:
        return title
    for names in REQUIREMENT_TITLES.values():
        old, new = names[_TYPE_INDEX[old_type]], names[_TYPE_INDEX[new_type]]
        if title == old:
            return new
        suffix = _SEPARATOR + old
        if title.endswith(suffix):
            tail = _SEPARATOR + new
            return title[:-len(suffix)][:TITLE_MAX_LEN - len(tail)] + tail
    return title
