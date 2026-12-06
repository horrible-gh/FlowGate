"""Which server code may write the rows of a few tables, read from the SQL literals of ``server/flowgate``.

* ``tokens`` rows are created only by the token repository, called only by the token service's issue point, so
  every issue path gets the same bookkeeping.
* ``graph_run_token_map`` rows are written only by the run store, and every ``run_store.map_token`` call names the
  kind of mapping (``map_kind=run_store.MAP_*``).
* The AI role tables keep their history: role slots are deleted only per group, card and role and never updated;
  role init rows only move from ``pending_init`` to ``initialized`` and are never deleted; stage assignments change
  only their mutable columns and are never deleted; role invocation records and account role defaults are never
  deleted and an update never rewrites a record's identity; the role package never touches ``graph_node_settings``.
"""
import ast
import re

TOKEN_REPOSITORY = "flowgate/account/identity/repository/tokens.py"
TOKEN_SERVICE = "flowgate/account/identity/tokens/service.py"
RUN_STORE = "flowgate/flow/graph/store/run_store.py"
MAP_KINDS = {"MAP_DISPATCH", "MAP_AI_START", "MAP_ATTEMPT"}
ASSIGNMENT_MUTABLE = {"stage_state", "fail_cause", "verdict", "intent_kind", "intent_exec_id", "updated_at"}
INVOCATION_IDENTITY = {"inv_id", "create_seq", "unit_key_hash", "ai_run_id", "launch_no", "origin_kind", "purpose",
                       "created_at", "prev_inv_id", "link_kind"}
VERB_TARGET = {"INSERT": "INTO", "DELETE": "FROM", "UPDATE": ""}


def sql_literals(tree: ast.Module) -> list[str]:
    """Whitespace-normalized string literals of a module, docstrings left out."""
    docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                  if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                  and node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    return [" ".join(node.value.split()) for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings]


def statements(sources, verb: str, table: str, prefix: str = "flowgate/") -> dict[str, list[str]]:
    """``{path: [literal]}`` of the literals that run ``verb`` on ``table``."""
    pattern = re.compile(rf"\b{verb}\s+{VERB_TARGET[verb]}\s*{table}\b", re.IGNORECASE)
    found = {}
    for path in sources.paths(prefix):
        if table not in sources.text[path] or sources.tree(path) is None:
            continue
        hits = [sql for sql in sql_literals(sources.tree(path)) if pattern.search(sql)]
        if hits:
            found[path] = hits
    return found


def all_statements(sources, verb: str, table: str) -> list[str]:
    return [sql for hits in statements(sources, verb, table).values() for sql in hits]


def assigned_columns(sql: str) -> set[str]:
    return set(re.findall(r"(\w+)\s*=", re.split(r"\bWHERE\b", sql, flags=re.IGNORECASE)[0].split(" SET ", 1)[-1]))


def calls_of(tree: ast.Module, receivers: set[str], method: str) -> list[ast.Call]:
    return [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == method and isinstance(node.func.value, ast.Name) and node.func.value.id in receivers]


def test_token_rows_are_created_by_the_token_repository_only(sources):
    assert set(statements(sources, "INSERT", "tokens")) == {TOKEN_REPOSITORY}


def test_token_repository_create_is_called_by_the_issue_point_only(sources):
    callers = {path for path in sources.paths("flowgate/") if ".create(" in sources.text[path]
               and sources.tree(path) is not None and calls_of(sources.tree(path), {"db_tokens", "tokens"}, "create")}

    assert callers == {TOKEN_SERVICE}


def test_token_map_rows_are_written_by_the_run_store_only(sources):
    assert set(statements(sources, "INSERT", "graph_run_token_map")) == {RUN_STORE}


def test_every_token_map_call_names_its_kind(sources):
    kinds, unnamed = set(), []
    for path in sources.paths("flowgate/"):
        if "run_store.map_token(" not in sources.text[path] or sources.tree(path) is None:
            continue
        for call in calls_of(sources.tree(path), {"run_store"}, "map_token"):
            kind = {keyword.arg: keyword.value for keyword in call.keywords}.get("map_kind")
            if (isinstance(kind, ast.Attribute) and isinstance(kind.value, ast.Name) and kind.value.id == "run_store"
                    and kind.attr in MAP_KINDS):
                kinds.add(kind.attr)
            else:
                unnamed.append(f"{path}:{call.lineno}")

    assert unnamed == []
    assert kinds == MAP_KINDS


def test_role_slots_are_deleted_per_group_card_and_role_and_never_updated(sources):
    deletes = all_statements(sources, "DELETE", "graph_node_role_slots")

    assert deletes, "the slot replacement no longer deletes through a literal"
    assert [sql for sql in deletes if not re.search(r"WHERE group_id = \? AND node_key = \? AND role = \?", sql)] == []
    assert all_statements(sources, "UPDATE", "graph_node_role_slots") == []


def test_role_init_rows_only_move_from_pending_to_initialized_and_are_never_deleted(sources):
    updates = all_statements(sources, "UPDATE", "graph_node_role_init")

    assert updates
    assert [sql for sql in updates if "SET state = 'initialized'" not in sql or "state = 'pending_init'" not in sql] == []
    assert all_statements(sources, "DELETE", "graph_node_role_init") == []


def test_stage_assignments_change_only_their_mutable_columns_and_are_never_deleted(sources):
    updates = all_statements(sources, "UPDATE", "graph_stage_assignments")

    assert updates
    assert {sql: assigned_columns(sql) - ASSIGNMENT_MUTABLE for sql in updates
            if assigned_columns(sql) - ASSIGNMENT_MUTABLE} == {}
    assert all_statements(sources, "DELETE", "graph_stage_assignments") == []


def test_role_records_and_account_defaults_are_never_deleted(sources):
    assert all_statements(sources, "DELETE", "ai_role_invocations") == []
    assert all_statements(sources, "DELETE", "user_ai_role_defaults") == []


def test_role_record_update_never_rewrites_its_identity_and_targets_an_open_record(sources):
    for sql in all_statements(sources, "UPDATE", "ai_role_invocations"):
        assert assigned_columns(sql) & INVOCATION_IDENTITY == set(), sql
        where = re.split(r"\bWHERE\b", sql, flags=re.IGNORECASE)[-1]
        assert "result = 'running'" in where or "IS NULL" in where, sql


def test_role_package_never_touches_card_settings(sources):
    pattern = re.compile(r"\b(FROM|INTO|UPDATE|JOIN)\s+graph_node_settings\b")
    touching = [path for path in sources.paths("flowgate/ai/roles/") if sources.tree(path) is not None
                and any(pattern.search(sql) for sql in sql_literals(sources.tree(path)))]

    assert touching == []


def test_statement_scan_skips_docstrings_and_reads_split_literals():
    verb = "IN" + "SERT"
    tree = ast.parse(f'"""{verb} into tokens is described here."""\nSQL = ("{verb} INTO tokens "\n       "(a) VALUES (?)")\n')

    assert sql_literals(tree) == [f"{verb} INTO tokens (a) VALUES (?)"]
    assert assigned_columns("UPDATE t SET a = ?, b = ? WHERE c = ?") == {"a", "b"}
