"""FlowGate MVP — YAML header parsing + required field validation."""
from __future__ import annotations

import re
from datetime import date

from flowgate.shared.id_validators import DOC_ID

# Header field constants, the group id parser and the submission header normalization live in
# header_fields / header_normalize; every name is re-exported here.
from flowgate.workspace.document.core.header_fields import (  # noqa: F401
    CONFIRM_REQUIRED, DICT_BLOCK_KEYS, GROUP_REQUIRED_EXEMPT, GROUP_SEQ_DIGITS, INBOX_TARGET_TYPES,
    LIST_BLOCK_KEYS, NEXT_REQUIRED_TYPES, NEXT_VALID_VALUES, NR_TR_TYPES, REQUIRED_FIELDS,
    TARGET_ID_DOC_ID_PATTERN, TARGET_ID_PREFIX_PATTERN, TITLE_MAX_LEN, TV_REQUIRED_FIELDS, TV_TARGET_PREFIX,
    TVR_REQUIRED_FIELDS, TVR_TARGET_PREFIX, VALID_BOOL_LITERALS, VALID_PASS_CRITERIA, VALID_PRIORITIES,
    VALID_TV_TYPES, VALID_TVR_SUMMARY_STATUS, VALID_TYPES, parse_group_id,
)
from flowgate.workspace.document.core.header_normalize import (  # noqa: F401
    _ALL_HEADER_KEY_LABELS, _FENCE_LINE_RE, _HEADER_CANDIDATE_WINDOW, _HEADER_DOC_NUMBER_RE,
    _HEADER_PREFIX_RE, _HEADER_SLUG_RE, _HEADER_TARGET_ID_FIELD_RE, _HEADER_TARGET_ID_LABEL_RE,
    _LEADING_FRONTMATTER_OPEN_RE, _NEXT_HEADER_SECTION_GAP_RE, _NEXT_HEADER_SECTION_HEADING_RE,
    _NEXT_HEADER_SECTION_MARKER, _NO_KEY_LOOKAHEAD, _SHORT_TARGET_ID_RE, _TITLE_FOREIGN_FIELD_RE,
    _TITLE_FOREIGN_KEYS, _TRAILING_TARGET_ID_LINE_RE, _header_candidate_positions, _header_group_is_valid,
    _header_is_inside_fence, _header_span_eol, _header_target_id_is_valid, _header_value_is_plausible,
    _match_header_sequence, _title_repeats_a_header_key, normalize_submission_header,
)


def _normalize_allowed_projects(
    allowed_projects: set[str] | list[dict],
) -> tuple[set[str], set[tuple[str, str]]]:
    """Normalize the allowed project set and the allowed (project, module) pair set."""
    if isinstance(allowed_projects, set):
        return allowed_projects, set()

    project_names: set[str] = set()
    project_module_pairs: set[tuple[str, str]] = set()
    for row in allowed_projects:
        project = (row.get("project") or "").strip()
        module = (row.get("module") or "").strip()
        if not project:
            continue
        project_names.add(project)
        project_module_pairs.add((project, module))

    return project_names, project_module_pairs


def parse_yaml_header(content: str) -> tuple[dict | None, str]:
    """Parse the YAML header.

    Returns:
        (header_dict, error_message). On success, error_message is an empty string.
    """
    # A UTF-8 BOM survives str.strip() (U+FEFF is not whitespace), so without
    # this a BOM-prefixed body reports "no YAML header" and every frontmatter
    # guard downstream reads it as "nothing declared" — the fail-open the earlier implementation 2.3
    # closes. strip_bom is the one place that knowledge lives.
    content = strip_bom(content.strip())
    if not content.startswith("---"):
        return None, "No YAML header found (must start with ---)"

    end_idx = content.find("---", 3)
    if end_idx == -1:
        return None, "YAML header is not closed (closing --- required)"

    yaml_block = content[3:end_idx].strip()
    header: dict = {}
    collecting_list_key: str | None = None
    collecting_dict_key: str | None = None
    for raw_line in yaml_block.split("\n"):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            if collecting_list_key is not None:
                collecting_list_key = None
            if collecting_dict_key is not None:
                collecting_dict_key = None
            continue

        if collecting_list_key is not None:
            list_item = re.match(r"^\s+-\s+(.+)$", raw_line)
            if list_item:
                header[collecting_list_key].append(list_item.group(1).strip())
                continue
            else:
                collecting_list_key = None
                # fall through to process this line normally

        if collecting_dict_key is not None:
            dict_item = re.match(r"^\s+([\w]+)\s*:\s*(.+)$", raw_line)
            if dict_item:
                header[collecting_dict_key][dict_item.group(1).strip()] = dict_item.group(2).strip()
                continue
            else:
                collecting_dict_key = None
                # fall through to process this line normally

        block_match = re.match(r"^([\w]+)\s*:\s*$", line)
        if block_match:
            block_key = block_match.group(1).strip()
            if block_key in LIST_BLOCK_KEYS:
                header[block_key] = []
                collecting_list_key = block_key
                continue
            if block_key in DICT_BLOCK_KEYS:
                header[block_key] = {}
                collecting_dict_key = block_key
                continue

        match = re.match(r"^([\w]+)\s*:\s*(.+)$", line)
        if match:
            header[match.group(1).strip()] = match.group(2).strip()

    if not header:
        return None, "YAML header is empty"

    return header, ""


_FRONTMATTER_KNOWN_KEYS = (
    "next_type", "next_type_detail", "project", "module", "group",
    "group_id", "title", "target_id", "type", "type_detail", "doc_number",
)
# Longest label first so "group_id" is never shadowed by "group"; the
# lookbehind keeps "type" from matching inside "next_type".
_FRONTMATTER_EMBEDDED_KEY_RE = re.compile(
    r"(?<![\w-])(?P<key>"
    + "|".join(re.escape(k) for k in sorted(_FRONTMATTER_KNOWN_KEYS, key=len, reverse=True))
    + r")[ \t]*:[ \t]*(?P<value>\S+)"
)
# A line is a partial collapse when at least two *known* key traces share it:
# the key the parser actually kept, plus one or more further key/value pairs
# that got swallowed into its value. Two traces is the smallest chain that can
# exist ("module: default group: 0460"), and any longer chain trips the same
# test. A lone key-shaped fragment inside a value is ordinary authored text — a
# title naming the field, a note, a URL, a doc excerpt — and the earlier implementation 2.3
# explicitly forbids judging it on the key name alone, so the embedded pair
# must also carry a *plausible value* for that key before it counts.
_FRONTMATTER_MIN_KEY_TRACES = 2


def _frontmatter_embedded_fields(value: object) -> set[str]:
    """Distinct known keys that appear inside a *scalar* value as a plausible
    key/value pair.

    Lists and nested dicts are deliberately not inspected: normal list/nested
    handling is a preserved parse contract, and a list item such as
    "- target_id: <an example>" is authored content, not evidence of a collapse.
    """
    if not isinstance(value, str):
        return set()
    return {
        m.group("key")
        for m in _FRONTMATTER_EMBEDDED_KEY_RE.finditer(value)
        if _header_value_is_plausible(m.group("key"), m.group("value"))
    }


def _frontmatter_entry_is_collapsed(key: str, value: object) -> bool:
    embedded = _frontmatter_embedded_fields(value)
    if not embedded:
        return False
    traces = set(embedded)
    if key in _FRONTMATTER_KNOWN_KEYS:
        traces.add(key)
    return len(traces) >= _FRONTMATTER_MIN_KEY_TRACES


def strip_bom(text: str) -> str:
    """Drop a leading UTF-8 BOM. ``str.strip()`` does not: U+FEFF is not
    whitespace, so every "does this start with ---?" test has to go through
    here or a BOM-prefixed frontmatter silently stops being frontmatter."""
    return text[1:] if text.startswith("\ufeff") else text


def looks_like_frontmatter(text: object) -> bool:
    """True when `text` opens a ``---`` frontmatter block, BOM or not.

    Callers gate their frontmatter checks on this so the ambiguity verdict, the
    identity comparison and parse_yaml_header all agree on *what counts as
    frontmatter* — a BOM-prefixed body must not slip past a guard that a
    BOM-less one is held to.
    """
    if not isinstance(text, str):
        return False
    return strip_bom(text).lstrip().startswith("---")


# `\r?$` for the same reason as _FENCE_LINE_RE: a CRLF document's closing
# delimiter line is "---\r" as far as MULTILINE `$` is concerned.
_FRONTMATTER_CLOSE_LINE_RE = re.compile(r"(?m)^[ \t]*---[ \t]*\r?$")


def frontmatter_parse_is_ambiguous(text: str) -> bool:
    """True when `text` opens a real ``---``-delimited frontmatter block whose
    parse is unclosed, truncated, or plausibly *partial* — one or more collapsed
    "key: value" pairs swallowed into a single line's greedy value (the
    finding: parse_yaml_header's first-key + greedy-rest-of-line regex
    accepts this silently, so a later identity check on a field that never
    made it into the header dict sees "absent" rather than "conflicting" and
    fail-opens). Callers use this to turn that fail-open into an explicit
    reject before the identity-mismatch guard runs. Returns False for text
    that is not `---`-delimited at all — that is normal document body, not
    frontmatter, and is out of scope here.
    """
    if not isinstance(text, str):
        return False
    body = strip_bom(text).strip()
    if not body.startswith("---"):
        return False
    close = _FRONTMATTER_CLOSE_LINE_RE.search(body, 3)
    if close is None:
        # Opened and never really closed. Three hyphens sitting inside an
        # ordinary scalar ("title: a --- b") are not a delimiter — only a
        # standalone "---" line is — so accepting the first literal "---" here
        # would fail a malformed body open.
        return True
    if body.find("---", 3) != close.start():
        # parse_yaml_header cuts the block at the first literal "---", so when
        # that is not the real delimiter line, the header dict it returns is a
        # truncated parse: fields past the cut never got compared.
        return True
    header, parse_error = parse_yaml_header(body)
    if parse_error or not isinstance(header, dict):
        return True
    return any(_frontmatter_entry_is_collapsed(k, v) for k, v in header.items())


def lint_header(
    header: dict,
    allowed_projects: set[str],
    allowed_project_modules: set[tuple[str, str]] | None = None,
) -> list[str]:
    """Validate a parsed header. Return the list of errors."""
    errors: list[str] = []
    doc_type = header.get("type", "")

    # CONFIRM memos use separate rules
    if doc_type == "CONFIRM":
        for field in CONFIRM_REQUIRED:
            if field not in header or not header[field]:
                errors.append(f"CONFIRM required field missing: {field}")
        return errors

    # Required fields for general memos
    for field in REQUIRED_FIELDS:
        if field not in header or not header[field]:
            errors.append(f"Required field missing: {field}")
    if errors:
        return errors

    # Valid type values
    if doc_type not in VALID_TYPES:
        errors.append(
            f"Invalid type: '{doc_type}' (allowed: {', '.join(sorted(VALID_TYPES))})"
        )

    # Validate title length (P-001 validation 5)
    title = header.get("title", "")
    if len(title) > TITLE_MAX_LEN:
        errors.append(f"title must be {TITLE_MAX_LEN} characters or fewer")

    # Validate group_id (P-001 validations 9 and 10)
    group_id = (header.get("group_id") or "").strip()
    if doc_type not in GROUP_REQUIRED_EXEMPT:
        if not group_id:
            errors.append(f"{doc_type} type requires a group_id field")
        else:
            parsed = parse_group_id(group_id)
            if parsed is None:
                errors.append(
                    "group_id format error: {project}.{module}.{seq} (seq must be a 4-digit number)"
                )
            else:
                header_prefix = header.get("project", "") + "." + (header.get("module") or "")
                gid_prefix = parsed["project"] + "." + parsed["module"]
                if gid_prefix != header_prefix:
                    errors.append(
                    "group_id project/module does not match header values"
                    )

    # Validate target_id (P-001 validation 7) — extended to INBOX_TARGET_TYPES
    if doc_type in INBOX_TARGET_TYPES:
        target_id = (header.get("target_id") or "").strip()
        if not target_id:
            errors.append(f"{doc_type} type requires a target_id field")
        elif (not DOC_ID.fullmatch(target_id) if doc_type in {"T2", "TR2"}
              else not TARGET_ID_DOC_ID_PATTERN.match(target_id)):
            errors.append(
                "target_id format error: {project}-{module}-{TYPE}{seq} (e.g. server-test-R001)"
            )

    if doc_type == "TV":
        for field in TV_REQUIRED_FIELDS:
            if field not in header or not str(header[field]).strip():
                errors.append(f"TV required field missing: {field}")

        tv_type = (header.get("tv_type") or "").strip()
        if tv_type and tv_type not in VALID_TV_TYPES:
            errors.append(
                f"Invalid tv_type: '{tv_type}' "
                f"(allowed: {', '.join(sorted(VALID_TV_TYPES))})"
            )

        pass_criteria = (header.get("pass_criteria") or "").strip()
        if pass_criteria and pass_criteria not in VALID_PASS_CRITERIA:
            errors.append(
                f"Invalid pass_criteria: '{pass_criteria}' "
                f"(allowed: {', '.join(sorted(VALID_PASS_CRITERIA))})"
            )

        errors.extend(validate_target_id_prefix(target_id=(header.get("target_id") or ""), expected_prefix=TV_TARGET_PREFIX, field_label="TV.target_id"))
        errors.extend(validate_clear_scope(header.get("clear_scope")))

    if doc_type == "TVR":
        for field in TVR_REQUIRED_FIELDS:
            if field not in header or not str(header[field]).strip():
                errors.append(f"TVR required field missing: {field}")

        summary_status = (header.get("summary_status") or "").strip()
        if summary_status and summary_status not in VALID_TVR_SUMMARY_STATUS:
            errors.append(
                f"Invalid summary_status: '{summary_status}' "
                f"(allowed: {', '.join(sorted(VALID_TVR_SUMMARY_STATUS))})"
            )

        errors.extend(validate_target_id_prefix(target_id=(header.get("target_id") or ""), expected_prefix=TVR_TARGET_PREFIX, field_label="TVR.target_id"))

    # Validate approved_files (T036) — DC type only
    if doc_type == "DC":
        approved = header.get("approved_files")
        if not approved:
            errors.append("DC type requires at least one entry in the approved_files field")

    # Validate next (P-001 validation 8)
    if doc_type in NEXT_REQUIRED_TYPES:
        next_val = (header.get("next") or "").strip()
        if not next_val:
            errors.append(f"{doc_type} type requires a next field")
        elif next_val not in NEXT_VALID_VALUES:
            errors.append(
                f"Invalid next: '{next_val}' (allowed: {', '.join(sorted(NEXT_VALID_VALUES))})"
            )

    # Allowed project set — skip validation when empty
    project = header.get("project", "")
    if allowed_projects and project not in allowed_projects:
        errors.append(
            f"Disallowed project: '{project}' (allowed: {', '.join(sorted(allowed_projects))})"
        )

    # Module validation rules:
    # 1) If (project, "") is registered, all modules are allowed
    # 2) Otherwise, an exact (project, module) match is required
    #    (including when module is an empty string)
    module = (header.get("module") or "").strip()
    if allowed_project_modules:
        if (project, "") in allowed_project_modules:
            pass
        elif (project, module) not in allowed_project_modules:
            errors.append(f"Disallowed module combination: '{project}/{module}'")

    errors.extend(
        validate_metadata_values(
            header.get("owner"),
            header.get("priority"),
            header.get("due_date"),
        )
    )

    return errors


def validate_metadata_values(
    owner: str | None,
    priority: str | None,
    due_date: str | None,
) -> list[str]:
    """Validate the format of optional metadata (owner/priority/due_date)."""
    errors: list[str] = []

    if priority is not None and str(priority).strip():
        p = str(priority).strip().lower()
        if p not in VALID_PRIORITIES:
            errors.append(
                f"Invalid priority: '{priority}' (allowed: {', '.join(sorted(VALID_PRIORITIES))})"
            )

    if due_date is not None and str(due_date).strip():
        raw = str(due_date).strip()
        try:
            # Validate YYYY-MM-DD format
            date.fromisoformat(raw)
            if len(raw) != 10:
                raise ValueError("invalid format")
        except ValueError:
            errors.append("due_date must be in YYYY-MM-DD format")

    # owner is optional and may be empty
    return errors


def extract_target_doc_type(target_id: str) -> str | None:
    """Extract the document-type prefix from target_id."""
    match = TARGET_ID_PREFIX_PATTERN.match(target_id.strip())
    if not match:
        return None
    return match.group("doc_type")


def validate_target_id_prefix(target_id: str, expected_prefix: str, field_label: str) -> list[str]:
    """Validate the target_id prefix for TV/TVR documents."""
    if not target_id:
        return []

    target_doc_type = extract_target_doc_type(target_id)
    if target_doc_type is None:
        return []

    if target_doc_type != expected_prefix:
        return [
            f"{field_label} must reference a {expected_prefix}-prefixed document "
            f"(got: {target_doc_type})"
        ]
    return []


def validate_clear_scope(clear_scope: object) -> list[str]:
    """Validate the TV clear_scope block format."""
    if clear_scope is None:
        return []

    if not isinstance(clear_scope, dict):
        return [
            "clear_scope format error: a db/filesystem true|false block is required under clear_scope"
        ]

    errors: list[str] = []
    required_keys = {"db", "filesystem"}
    missing_keys = sorted(required_keys - set(clear_scope.keys()))
    if missing_keys:
        errors.append(
                "clear_scope format error: db/filesystem entries are required"
        )

    for key, value in clear_scope.items():
        normalized = str(value).strip().lower()
        if normalized not in VALID_BOOL_LITERALS:
            errors.append(
                f"clear_scope.{key} value must be true or false"
            )

    return errors


def _extract_body_from_content(content: str) -> str:
    """Extract the body after the YAML header."""
    stripped = content.strip()
    if not stripped.startswith("---"):
        return stripped
    end_idx = stripped.find("---", 3)
    if end_idx == -1:
        return stripped
    return stripped[end_idx + 3:].strip()


def _lint_q_body(body: str) -> list[str]:
    """Validate Q document body format (new T408 rules).

    Rules:
    1. At least one ### Q heading must exist
    2. No headings other than ### Q are allowed (### Q1, ## question body, # ..., etc.)
    3. Reject when the body after any ### Q heading is empty
    4. Do not place two questions on one line (### Q ... ### Q ... twice on one line)
    """
    lines = body.split("\n")

    # Rule 4: ### Q appears two or more times on one line
    for ln in lines:
        stripped = ln.strip()
        if len(re.findall(r"###\s+Q(?!\w)", stripped)) >= 2:
            return [
                f"Q body format violation: '### Q' appears more than once on the same line. "
                f"Each question must be on a separate line: '{stripped[:60]}'"
            ]

    # Rule 2: no headings other than ### Q
    for ln in lines:
        stripped = ln.strip()
        if re.match(r"^#{1,6}\s", stripped) and not re.match(r"^###\s+Q\s*$", stripped):
            return [
                f"Q body format violation: headings other than '### Q' are not allowed: '{stripped[:60]}'"
            ]

    # Rule 1: at least one ### Q heading
    q_positions = [i for i, ln in enumerate(lines) if re.match(r"^###\s+Q\s*$", ln.strip())]
    if not q_positions:
        return [
            "Q body format violation: no '### Q' heading found. Each question must start with a '### Q' heading."
        ]

    # Rule 3: reject when the body of any ### Q section is empty
    for idx, pos in enumerate(q_positions):
        next_pos = q_positions[idx + 1] if idx + 1 < len(q_positions) else len(lines)
        body_lines = [ln for ln in lines[pos + 1:next_pos] if ln.strip()]
        if not body_lines:
            return [
                f"Q body format violation: the body after '### Q' heading #{idx + 1} is empty. "
                "Each Q section must contain a question body."
            ]

    return []


def _lint_ds_body(body: str) -> list[str]:
    """Validate DLP/DB mentions in a DS document body (T033).

    A DS document must explicitly mention the required design artifacts
    (D/L/P/DB) in the body.
    """
    if not body:
        return [
            "A DS document must include design instruction content (D/L/P/DB entries) in the body. "
            "An empty body cannot enter InBox."
        ]
    # At least one of D, L, P, or DB must be mentioned (word-boundary based)
    if not re.search(r"\b(DB|D|L|P)\b", body):
        return [
            "The DS document body must specify the design target type (D/DB/L/P). "
            "Example: 'D design doc', 'L logic design', 'DB design', 'P protocol'"
        ]
    return []


def lint_file_content(content: str, allowed_projects: set[str] | list[dict]) -> tuple[dict | None, list[str]]:
    """Run parsing + validation in one step. Return (header, errors)."""
    header, parse_error = parse_yaml_header(content)
    if parse_error:
        return None, [parse_error]

    allowed_project_names, allowed_project_modules = _normalize_allowed_projects(allowed_projects)
    errors = lint_header(header, allowed_project_names, allowed_project_modules)

    # T029: validate Q-type body question formatting
    # (each question must be on a separate line)
    # T033: validate missing DLP/DB mentions in DS-type bodies
    if not errors and header:
        doc_type = header.get("type", "")
        body = _extract_body_from_content(content)
        if doc_type == "Q":
            errors.extend(_lint_q_body(body))
        elif doc_type == "DS":
            errors.extend(_lint_ds_body(body))

    return header, errors
