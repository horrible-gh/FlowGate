"""Document type / template CRUD."""
from __future__ import annotations
import re
from typing import Optional, Any

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_t = tables.document_types.c
_n = tables.document_type_names.c
_d = tables.document_type_descriptions.c
_r = tables.document_type_templates.c
_c = tables.document_type_template_contents.c


def _of_project(project_id: str | None):
    # A missing project matches no row; ``== None`` would match the global rows.
    return sa.null() if project_id is None else _r.project_id == project_id


def get_document_type(id: int) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.document_types).where(_t.id == id)
    )


def get_document_type_by_code(
    type_code: str, series: str, project_id: str | None = None
) -> Optional[dict]:
    store = get_store()
    if project_id is None:
        return store._fetch_one(
            sa.select(tables.document_types)
            .where(_t.type_code == type_code, _t.series == series, _t.project_id.is_(None))
        )
    return store._fetch_one(
        sa.select(tables.document_types)
        .where(_t.type_code == type_code, _t.series == series, _t.project_id == project_id)
    )


def list_document_types(
    project_id: str | None = None,
    series: str | None = None,
    locale: str = "ko",
    include_locales: bool = False,
) -> list[dict]:
    store = get_store()
    if project_id is None:
        conditions = [_t.project_id.is_(None)]
    else:
        conditions = [sa.or_(_t.project_id.is_(None), _t.project_id == project_id)]
    if series:
        conditions.append(_t.series == series)

    names = sa.select(_n.type_name).where(_n.document_type_id == _t.id)
    descriptions = sa.select(_d.description).where(_d.document_type_id == _t.id)
    in_project = _of_project(project_id)
    template_path = (
        sa.select(_r.template_path)
        .where(_r.type_code == _t.type_code, _r.is_active == 1, sa.or_(in_project, _r.project_id.is_(None)))
        .order_by(sa.case((in_project, 0), else_=1), _r.id.desc()).limit(1)
    )
    query = (
        sa.select(
            _t.id, _t.project_id, _t.type_code, _t.series, _t.color, _t.is_system, _t.is_active, _t.sort_order,
            _t.created_at, _t.updated_at,
            sa.func.coalesce(
                names.where(_n.locale == locale).scalar_subquery(),
                names.where(_n.locale == "ko").scalar_subquery(),
                _t.type_code,
            ).label("type_name"),
            sa.func.coalesce(
                descriptions.where(_d.locale == locale).scalar_subquery(),
                descriptions.where(_d.locale == "ko").scalar_subquery(),
                _t.description,
            ).label("description"),
            template_path.scalar_subquery().label("template_path"),
        )
        .where(*conditions).order_by(_t.series, _t.sort_order, _t.type_code)
    )
    try:
        rows = store._fetch_all(query)
        return _type_field_locales(store, rows, locale) if include_locales else rows
    except Exception:
        # Fallback for environments where document_type_names table does not yet exist
        rows = store._fetch_all(
            sa.select(tables.document_types)
            .where(*conditions).order_by(_t.series, _t.sort_order, _t.type_code)
        )
        return _type_field_locales(store, rows, locale) if include_locales else rows


_HANGUL = re.compile("[\uac00-\ud7a3]")
# The raw ``document_types`` columns are Korean or language-neutral; these languages read the per-language rows.
_TRANSLATED_LOCALES = ("en", "ja")


def type_names_in(locale: str) -> dict[int, str]:
    """``{document type id: name}`` of the ``locale`` rows, for en / ja; empty for ko, whose answers keep the column."""
    if locale not in _TRANSLATED_LOCALES:
        return {}
    rows = get_store()._fetch_all(
        sa.select(_n.document_type_id, _n.type_name).where(_n.locale == locale))
    return {row["document_type_id"]: row["type_name"] for row in rows}


def localize_korean_type_texts(row: dict, locale: str) -> dict:
    """A copy of a raw ``document_types`` row whose Korean ``type_name`` / ``description`` read in ``locale``
    (en / ja) where the type has that text. Other values, ko and the stored row stay as they are."""
    if locale not in _TRANSLATED_LOCALES:
        return row
    result = dict(row)
    for field, translated, columns in (("type_name", tables.document_type_names, _n),
                                       ("description", tables.document_type_descriptions, _d)):
        if not _HANGUL.search(result.get(field) or ""):
            continue
        found = get_store()._fetch_one(
            sa.select(translated).where(columns.document_type_id == result["id"], columns.locale == locale))
        if found and found.get(field):
            result[field] = found[field]
    return result


def create_document_type(data: dict[str, Any]) -> dict:
    store = get_store()
    now = now_iso()
    store._execute(
        "INSERT INTO document_types "
        "(project_id, type_code, series, color, is_system, is_active, sort_order, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            data.get("project_id"), data["type_code"], data["series"],
            data.get("color"),
            data.get("is_system", 0), data.get("is_active", 1), data.get("sort_order", 0),
            now, now,
        ],
    )
    row = get_document_type_by_code(
        data["type_code"], data["series"], data.get("project_id")
    )
    # Store localized name in document_type_names if provided
    type_name = data.get("type_name")
    locale = data.get("locale", "ko")
    if type_name and row:
        try:
            store._execute(
                "INSERT INTO document_type_names (document_type_id, locale, type_name)"
                " VALUES (?, ?, ?)"
                " ON CONFLICT(document_type_id, locale) DO UPDATE SET"
                " type_name = excluded.type_name",
                [row["id"], locale, type_name],
            )
        except Exception:
            pass  # document_type_names may not exist in legacy environments
    # Store localized description in document_type_descriptions if provided
    description = data.get("description")
    if description and row:
        try:
            store._execute(
                "INSERT INTO document_type_descriptions (document_type_id, locale, description)"
                " VALUES (?, ?, ?)"
                " ON CONFLICT(document_type_id, locale) DO UPDATE SET"
                " description = excluded.description",
                [row["id"], locale, description],
            )
        except Exception:
            pass  # document_type_descriptions may not exist in legacy environments
    return row  # type: ignore[return-value]


def update_document_type(id: int, updates: dict[str, Any]) -> Optional[dict]:
    store = get_store()
    # Extract type_name/description before building the SQL to avoid updating removed columns
    type_name = updates.pop("type_name", None)
    description = updates.pop("description", None)
    locale = updates.pop("locale", "ko")
    updates = {k: v for k, v in updates.items() if k not in ("id", "created_at")}
    updates["updated_at"] = now_iso()
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    store._execute(
        f"UPDATE document_types SET {set_clause} WHERE id = ?",
        [*updates.values(), id],
    )
    if type_name:
        try:
            store._execute(
                "INSERT INTO document_type_names (document_type_id, locale, type_name)"
                " VALUES (?, ?, ?)"
                " ON CONFLICT(document_type_id, locale) DO UPDATE SET"
                " type_name = excluded.type_name",
                [id, locale, type_name],
            )
        except Exception:
            pass  # document_type_names may not exist in legacy environments
    if description:
        try:
            store._execute(
                "INSERT INTO document_type_descriptions (document_type_id, locale, description)"
                " VALUES (?, ?, ?)"
                " ON CONFLICT(document_type_id, locale) DO UPDATE SET"
                " description = excluded.description",
                [id, locale, description],
            )
        except Exception:
            pass  # document_type_descriptions may not exist in legacy environments
    return get_document_type(id)


def delete_document_type(id: int) -> None:
    store = get_store()
    row = get_document_type(id)
    if row and row.get("is_system"):
        raise ValueError(f"System reserved document type id={id} cannot be deleted.")
    store._execute(sa.delete(tables.document_types).where(_t.id == id))


def get_template(id: int) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.document_type_templates).where(_r.id == id)
    )


def get_template_by_type(
    type_code: str, project_id: str | None = None
) -> Optional[dict]:
    store = get_store()
    if project_id is None:
        return store._fetch_one(
            sa.select(tables.document_type_templates)
            .where(_r.type_code == type_code, _r.project_id.is_(None), _r.is_active == 1)
        )
    return store._fetch_one(
        sa.select(tables.document_type_templates)
        .where(_r.type_code == type_code, _r.project_id == project_id, _r.is_active == 1)
    )


def create_template(data: dict[str, Any]) -> dict:
    store = get_store()
    now = now_iso()
    store._execute(
        sa.insert(tables.document_type_templates).values(
            # template_path is nullable since migration 044 (option D keeps the body in
            # document_type_template_contents, not on disk).
            project_id=data.get("project_id"), type_code=data["type_code"], template_path=data.get("template_path"),
            is_active=data.get("is_active", 1), uploaded_by=data.get("uploaded_by"),
            uploaded_at=data.get("uploaded_at", now),
        )
    )
    return get_template_by_type(  # type: ignore[return-value]
        data["type_code"], data.get("project_id")
    )


def delete_template(id: int) -> None:
    get_store()._execute(sa.delete(tables.document_type_templates).where(_r.id == id))


# ─────────────────────────────────────────────────────────────────────────────
# Template-body provision / management
# document_type_template_contents holds one markdown body per (template_id, locale).
# These functions own the SQL persistence; path and usability checks live in the app layer.
# ─────────────────────────────────────────────────────────────────────────────

# SUPPORTED_LOCALES order (ko, ja, en) — used for deterministic enumeration ordering.
_LOCALE_ORDER = sa.case({"ko": 0, "ja": 1, "en": 2}, value=_c.locale, else_=3)


def is_design_type(type_code: str) -> bool:
    """Single source of truth for 'is this a valid design type?'.

    True iff document_types has (type_code, series='design'). Shared by the
    Next-Step provision gate and the resolver (equivalence invariant).
    """
    row = get_store()._fetch_one(
        sa.select(_t.id).where(_t.type_code == type_code, _t.series == "design").limit(1)
    )
    return row is not None


def active_registry_rows(type_code: str, project_id: str | None) -> list[dict]:
    """Active registry rows for a type, project-first then global.

    Returns ≤2 rows ordered (project scope, then global), id DESC tiebreak. Only
    is_active=1 rows; the project row and/or the global (project_id IS NULL) row.
    """
    in_project = _of_project(project_id)
    return get_store()._fetch_all(
        sa.select(_r.id, _r.project_id, _r.type_code, _r.is_active)
        .where(_r.type_code == type_code, _r.is_active == 1, sa.or_(in_project, _r.project_id.is_(None)))
        .order_by(sa.case((in_project, 0), else_=1), _r.id.desc())
    )


def content_for(template_id: int, locale: str) -> Optional[str]:
    """Body for (template_id, locale), or None. PK exact match."""
    row = get_store()._fetch_one(
        sa.select(_c.content).where(_c.template_id == template_id, _c.locale == locale)
    )
    return row["content"] if row else None


def available_locales(template_id: int) -> list[str]:
    """Locales a template row actually holds, SUPPORTED_LOCALES order."""
    rows = get_store()._fetch_all(
        sa.select(_c.locale).where(_c.template_id == template_id).order_by(_LOCALE_ORDER)
    )
    return [r["locale"] for r in rows]


def template_owned_by(template_id: int, project_id: str) -> bool:
    """ownership gate — template_id belongs to project_id (else 404).

    Global rows (project_id IS NULL) are not project-scoped management targets.
    """
    row = get_store()._fetch_one(
        sa.select(_r.id).where(_r.id == template_id, _of_project(project_id))
    )
    return row is not None


def registry_with_locales(project_id: str, type_code: str) -> Optional[dict]:
    """E1 — registry row for (project, type) + held locales (ko,ja,en order)."""
    row = get_store()._fetch_one(
        sa.select(_r.id, _r.project_id, _r.type_code, _r.is_active, _r.uploaded_by, _r.uploaded_at)
        .where(_of_project(project_id), _r.type_code == type_code)
    )
    if not row:
        return None
    row = dict(row)
    row["locales"] = available_locales(row["id"])
    return row


def list_content_meta(template_id: int) -> list[dict]:
    """E2 — locale bodies (excluding raw content), byte-accurate, ko/ja/en order."""
    # Byte size is computed in Python: SQLite's LENGTH(CAST(content AS BLOB)) is not
    # portable (MySQL/PostgreSQL lack a BLOB cast); the locale rows are few (ko/ja/en).
    rows = get_store()._fetch_all(
        sa.select(_c.locale, _c.content, _c.updated_by, _c.updated_at)
        .where(_c.template_id == template_id).order_by(_LOCALE_ORDER)
    )
    for r in rows:
        content = r.pop("content", None) or ""
        r["bytes"] = len(content.encode("utf-8"))
    return rows


def get_content_row(template_id: int, locale: str) -> Optional[dict]:
    """E3 — single locale body, full content row."""
    return get_store()._fetch_one(
        sa.select(_c.template_id, _c.locale, _c.content, _c.updated_by, _c.updated_at)
        .where(_c.template_id == template_id, _c.locale == locale)
    )


def ensure_registry(project_id: str, type_code: str, user_id: str | None) -> int:
    """E4 (a) — ensure a registry row exists (is_active=0 on create),
    preserving is_active/uploaded_* if it already exists. Returns the row id.
    """
    store = get_store()
    store._execute(
        "INSERT INTO document_type_templates "
        "(project_id, type_code, template_path, is_active, uploaded_by, uploaded_at) "
        "VALUES (?, ?, NULL, 0, ?, ?) "
        "ON CONFLICT(project_id, type_code) DO NOTHING",
        [project_id, type_code, user_id, now_iso()],
    )
    row = store._fetch_one(
        "SELECT id FROM document_type_templates "
        "WHERE project_id = ? AND type_code = ?",
        [project_id, type_code],
    )
    return row["id"]  # type: ignore[index]


def upsert_content(
    template_id: int, locale: str, content: str, user_id: str | None
) -> bool:
    """Register or replace a locale body (no redeploy, idempotent timestamp).

    Returns True if a new row was inserted (created), False if it updated/no-op.
    Unchanged content re-PUT keeps updated_by/at (idempotent).
    """
    store = get_store()
    existed = store._fetch_one(
        "SELECT 1 FROM document_type_template_contents "
        "WHERE template_id = ? AND locale = ?",
        [template_id, locale],
    )
    store._execute(
        "INSERT INTO document_type_template_contents "
        "(template_id, locale, content, updated_by, updated_at) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(template_id, locale) DO UPDATE SET "
        "  content    = excluded.content, "
        "  updated_by = CASE WHEN document_type_template_contents.content = excluded.content "
        "                    THEN document_type_template_contents.updated_by ELSE excluded.updated_by END, "
        "  updated_at = CASE WHEN document_type_template_contents.content = excluded.content "
        "                    THEN document_type_template_contents.updated_at ELSE excluded.updated_at END",
        [template_id, locale, content, user_id, now_iso()],
    )
    return existed is None


def count_other_locales(template_id: int, locale: str) -> int:
    """E6 (a) — number of bodies in OTHER locales (ko-fallback delete guard)."""
    # A missing locale matches no row; ``!= None`` would match every row.
    other = sa.null() if locale is None else _c.locale != locale
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("others")).select_from(tables.document_type_template_contents)
        .where(_c.template_id == template_id, other)
    )
    return row["others"] if row else 0


def delete_content(template_id: int, locale: str) -> bool:
    """E6 (b) — delete a locale body. Returns True if a row existed."""
    store = get_store()
    existed = store._fetch_one(
        sa.select(_c.template_id).where(_c.template_id == template_id, _c.locale == locale)
    )
    store._execute(
        sa.delete(tables.document_type_template_contents)
        .where(_c.template_id == template_id, _c.locale == locale)
    )
    return existed is not None


def set_template_active(template_id: int, project_id: str, is_active: int) -> bool:
    """E7 — activation toggle (project-scoped). Returns True if a row matched."""
    store = get_store()
    matched = store._fetch_one(
        sa.select(_r.id).where(_r.id == template_id, _of_project(project_id))
    )
    if not matched:
        return False
    store._execute(
        sa.update(tables.document_type_templates)
        .where(_r.id == template_id, _of_project(project_id)).values(is_active=is_active)
    )
    return True


def _type_field_locales(store, rows, locale):
    """Expose provenance per field without changing the console list contract."""
    result = []
    for original in rows:
        row = dict(original)
        for field, columns in (("type_name", _n), ("description", _d)):
            resolved = None
            for candidate in dict.fromkeys((locale, "ko")):
                values = store._fetch_one(
                    sa.select(columns[field])
                    .where(columns.document_type_id == row["id"], columns.locale == candidate))
                if values and values.get(field):
                    row[field] = values[field]
                    resolved = candidate
                    break
            row[field + "_locale"] = resolved
            if resolved is None:
                row[field] = row["type_code"] if field == "type_name" else ""
        result.append(row)
    return result
