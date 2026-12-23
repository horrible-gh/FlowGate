"""Which shipped migration file a recorded file name stands for.

The previous method recorded an applied migration in the ``migrations`` table by its file name alone, and some files got
another name after databases had applied them. A database is taken over by comparing these names; this module only
compares them and never opens a database.

``RENAMES`` lists the renames that are known. More than one old name may lead to the same new name: parallel branches
gave one file different names, and a database holds only one of these histories. An entry never expires; an old name
that no database has is simply not found. ``find_renamed_migrations`` finds further renames from the names themselves.
"""

from __future__ import annotations

import re
from typing import Collection

# "042a_tokens_review_scope.sql" and "042_tokens_review_scope.sql" are the same
# migration; "042_project_messages.sql" is a different one that merely shares the
# number. The key keeps the number AND the slug and drops only the disambiguating
# letters between them, so a match means "same number, same name".
_LETTER_SUFFIX = re.compile(r"^(\d+)[A-Za-z]*_")

# The whole ordinal, letters included. Only the second pass of the finder uses this,
# and only because there the number itself is what the rename changed.
_ORDINAL = re.compile(r"^\d+[A-Za-z]*_")

# (old file name, new file name). The three dialect directories use identical
# file names, so one table covers sqlite, mysql and postgres alike.
RENAMES: tuple[tuple[str, str], ...] = (
    ("031_remove_unused_log_doctype.sql", "031a_remove_unused_log_doctype.sql"),
    ("042_tokens_review_scope.sql", "042a_tokens_review_scope.sql"),
    ("043_tokens_dry_run_count.sql", "043a_tokens_dry_run_count.sql"),
    (
        "062_tokens_workflow_sequence_edit_scope.sql",
        "062a_tokens_workflow_sequence_edit_scope.sql",
    ),
    ("063_tokens_conflict_merge_id.sql", "063a_tokens_conflict_merge_id.sql"),
    ("067_auth_sessions.sql", "067a_auth_sessions.sql"),
    ("074_test_run_cancel_status.sql", "074a_test_run_cancel_status.sql"),
    ("074_ai_invoke_chain_progress.sql", "074b_ai_invoke_chain_progress.sql"),
    ("074a_ai_invoke_chain_progress.sql", "074b_ai_invoke_chain_progress.sql"),
    ("074_document_type_descriptions.sql", "074c_document_type_descriptions.sql"),
    ("074b_document_type_descriptions.sql", "074c_document_type_descriptions.sql"),
    ("075_tokens_chat_scope.sql", "075a_tokens_chat_scope.sql"),
    ("076_ai_invoke_paused_provider.sql", "076a_ai_invoke_paused_provider.sql"),
    ("076_ai_invoke_runs.sql", "076b_ai_invoke_runs.sql"),
    # 078/079: two independent already-applied histories converge on each final
    # name (module docstring above). continuation_auto_approve and
    # ai_invoke_step_timeout happen to already match the sibling history's
    # letter, so only this branch's own bare-number history needs an entry;
    # seed_work_plan_doctype and workflow_sequence_note_source were assigned
    # different letters on each side and need one entry per side.
    ("078_continuation_auto_approve.sql", "078a_continuation_auto_approve.sql"),
    ("078_seed_work_plan_doctype.sql", "078b_seed_work_plan_doctype.sql"),
    ("078a_seed_work_plan_doctype.sql", "078b_seed_work_plan_doctype.sql"),
    ("079_ai_invoke_step_timeout.sql", "079a_ai_invoke_step_timeout.sql"),
    ("079_workflow_sequence_note_source.sql", "079b_workflow_sequence_note_source.sql"),
    ("079a_workflow_sequence_note_source.sql", "079b_workflow_sequence_note_source.sql"),
    # 080 ordinal collided between
    # 080_ai_invoke_prompt_audit.sql and 080_workflow_sequence_provider.sql.
    # The provider file is the later arrival, so it moves to the next free ordinal
    # instead of taking a letter suffix.
    #
    # the ordinal it landed on, 081, turned out to already be taken
    # too — the earlier change independently added 081_document_origin_snapshot.sql in a
    # parallel branch that could not see this file's 081 (the same class of collision the earlier implementation
    # itself was fixing, one ordinal later). Unlike 080, this one was not caught by
    # `test_no_two_migrations_share_an_ordinal` before it shipped, and a real
    # `DatabaseMigrator` reboot hit it as `duplicate column name: provider_id`. THREE already-
    # applied histories exist for this file, and no database holds more than one, so (078/079's
    # situation, module docstring above) every entry converges directly on the final name
    # rather than chaining through the now-taken 081:
    #
    #   080_… databases migrated before the earlier implementation moved the file off 080.
    #   080b_…  what the dev deployment (FlowGate-dev/server/storage/flowgate.db) actually
    #           holds — a letter suffix assigned in yet another branch, for the very same
    #           080 collision, before the earlier implementation chose to move the file instead. Read straight
    #           off that database's `migrations` table while diagnosing this rejection.
    #   081_… databases migrated after the earlier implementation but before this fix. This is what the stg
    #           deployment's PostgreSQL ledger holds.
    #
    # The prompt-audit side of the same collision is a pure letter-suffix rename on an unchanged
    # ordinal, so `find_renamed_migrations` finds it as well; the entry is kept
    # anyway because the finder runs after this table and nothing else pins the pair.
    ("080_ai_invoke_prompt_audit.sql", "080a_ai_invoke_prompt_audit.sql"),
    ("080_workflow_sequence_provider.sql", "081a_workflow_sequence_provider.sql"),
    ("080b_workflow_sequence_provider.sql", "081a_workflow_sequence_provider.sql"),
    ("081_workflow_sequence_provider.sql", "081a_workflow_sequence_provider.sql"),
    # this group authored its ledger migration as 085 against a base whose
    # newest file on disk was 083. origin/main has since merged 084_ai_invoke_provider_pin.sql and
    # 085_conversation_backward_page_audit.sql, so 085 is taken and both of this group's files move
    # up one — the later arrival takes the next free ordinal, the same rule the earlier implementation applied to
    # 080_workflow_sequence_provider.sql. Any database that already ran this branch under the old
    # names (a developer checkout, the preview slot) is carried across by these lines; without
    # them the MySQL dialect of the ledger file would re-run its `group_git_state` ADD COLUMNs,
    # which carry no IF NOT EXISTS, and the boot migration would fail.
    #
    # a parallel group reached 086 first, so the ledger file moves once more, to
    # 086a_tr_commit_ledger.sql — a letter suffix rather than the next free number, so it keeps its
    # position between the sibling's 086 and this group's own 087/088. That makes **two** already-
    # applied histories for one file (078/079's situation, module docstring above): databases that
    # ran this branch before the first move hold `085_tr_commit_ledger.sql`, databases that ran it
    # after hold `086_tr_commit_ledger.sql`, and no database holds both. Each history therefore
    # gets its own entry converging directly on the final name — never chained through the
    # intermediate 086, which would leave whichever side is not visited first pointing at a name
    # no longer on disk. The reapply file keeps its existing 086 -> 087 history untouched: that is
    # a different file, and 086_tr_commit_reapply.sql never collided with anything.
    ("086_ai_invoke_paused_provider_fk.sql", "086a_ai_invoke_paused_provider_fk.sql"),
    ("086_ai_invoke_restart_max_attempts.sql", "086b_ai_invoke_restart_max_attempts.sql"),
    ("086_ai_invoke_run_diagnostics.sql", "086c_ai_invoke_run_diagnostics.sql"),
    ("085_tr_commit_ledger.sql", "086d_tr_commit_ledger.sql"),
    ("086_tr_commit_ledger.sql", "086d_tr_commit_ledger.sql"),
    ("086a_tr_commit_ledger.sql", "086d_tr_commit_ledger.sql"),
    ("086_tr_commit_reapply.sql", "087_tr_commit_reapply.sql"),
    # this migration shipped as
    # 095_ai_invoke_api_diagnostics.sql and was renamed to its current slug,
    # 095_ai_invoke_run_transport_diagnostics.sql, with no numbering collision --
    # the ordinal 095 never moved, only the name after it did, so neither pass
    # of `find_renamed_migrations` catches it (pass 1 needs the same slug
    # with only a letter suffix differing; pass 2 needs the same slug at a
    # different number). Confirmed against the shared dev preview's live
    # database (FlowGate/storage/flowgate.db): its `migrations` table holds
    # `095_ai_invoke_api_diagnostics.sql`, and `ai_invoke_runs` already carries
    # operator_api_base/transport_api_base/last_tool_name -- three of the ten
    # columns this file adds -- so a reboot against the renamed file re-ran the
    # first ADD COLUMN and failed with "duplicate column name: operator_api_base".
    ("095_ai_invoke_api_diagnostics.sql", "095_ai_invoke_run_transport_diagnostics.sql"),
    # (main merge): this group authored its two migrations
    # as 093/094 against a base whose newest file was 092. origin/main has since merged
    # 093_openai_api_base_url_contract.sql, 094_ai_invoke_provider_selection.sql,
    # 094_register_context_failures.sql, 095_… and 096_…, so both of this group's files
    # move to the next free ordinals -- the same "later arrival takes the next free
    # number" rule as the other renames. Neither file creates anything a second
    # run would survive (the sqlite/postgres CREATE TABLE carry IF NOT EXISTS, but the
    # MySQL project_ai_leases INDEX clause does not), and any checkout that already ran
    # this branch under the old names is carried across by these two lines.
    ("093_git_terminal_cleanup.sql", "097_git_terminal_cleanup.sql"),
    ("094_project_ai_leases.sql", "098_project_ai_leases.sql"),
    # (main merge): this group authored 102/103/104 against a
    # base whose newest file on disk was 101. origin/main has since merged
    # 102_ai_invoke_review_loop_card_dismissed.sql, 103_group_ai_lease_events.sql,
    # 103_tr_commit_ledger_terminal_reopen.sql and 104_document_review_provider_provenance.sql,
    # so all three of this group's files move to the ordinals that are free on both sides --
    # the same "later arrival takes the next free number" rule. Neither renumbered
    # file survives a second run (the sqlite tokens rebuild drops
    # and recreates the table; the MySQL/postgres ADD COLUMNs carry no IF NOT EXISTS), so any
    # checkout that already ran this branch under the old numbers is carried by these lines.
    #
    # main's own 104_document_review_provider_provenance.sql is deliberately NOT in this table:
    # it keeps its name, this branch carries a byte-identical copy of it, and the databases that
    # already applied it (stg PostgreSQL, the dev preview) must go on skipping it by that name.
    ("102_test_run_cases_assert_evidence.sql", "105_test_run_cases_assert_evidence.sql"),
    ("103_test_runs_failure_origin.sql", "106_test_runs_failure_origin.sql"),
    (
        "104_tokens_failure_origin_review_scope.sql",
        "107_tokens_failure_origin_review_scope.sql",
    ),
    # this group authored its work-base migration as 118 against
    # a main whose newest file was 117. The unmerged sibling the earlier change already
    # carries 118_snapshot_lineage.sql in all three dialects, so this file takes the next
    # ordinal free on both sides, following the same later-arrival rule as the earlier
    # renames. The MySQL/postgres ADD COLUMN
    # carries no IF NOT EXISTS, so a checkout that already ran this branch under 118 (the
    # preview slot, a developer database) would fail to boot without this line.
    ("118_group_work_base_ref.sql", "119_group_work_base_ref.sql"),
    # this group authored its three migrations as 200/200/201 while
    # feature/v0.2.0 meanwhile claimed 200_server_logs, 201 (two files) and 202. The later
    # arrival takes the next free ordinals (203-205) and keeps its own relative order. A
    # checkout that already ran this branch under the old numbers is carried by these lines.
    ("200_question_loop_waits.sql", "203_question_loop_waits.sql"),
    ("200_question_search_audits.sql", "204_question_search_audits.sql"),
    ("201_review_count_exclusions.sql", "205_review_count_exclusions.sql"),
    # 226/227/228: two parallel groups each took the same three numbers (ai_evaluation_* and
    # user_card_layout vs. user_designer_*). The name-order first file keeps its bare number and the
    # second takes a letter (226a/227a/228a), so the applied order does not change and 229+ stay put.
    ("226_user_designer_font_scale.sql", "226a_user_designer_font_scale.sql"),
    ("227_user_designer_view.sql", "227a_user_designer_view.sql"),
    ("228_user_designer_view_tabs.sql", "228a_user_designer_view_tabs.sql"),
    ("228_ai_evaluation_target_rounds.sql", "228b_ai_evaluation_target_rounds.sql"),
    ("231_group_ai_leases_edit_once_restore.sql", "231a_group_ai_leases_edit_once_restore.sql"),
    ("233_tr_self_check_copy_key.sql", "233a_tr_self_check_copy_key.sql"),
)


def planned_renames(applied: Collection[str],
                    renames: tuple[tuple[str, str], ...] = RENAMES) -> list[tuple[str, str, bool]]:
    """What carrying ``applied`` over takes, in order: (old name, new name, whether the new one is recorded by then).

    The flag counts the steps before: two old names may converge on one new name.
    """
    names, steps = set(applied), []
    for old, new in renames:
        if old in names:
            steps.append((old, new, new in names))
            names.discard(old)
            names.add(new)
    return steps


def migration_key(filename: str) -> str:
    """Collapse a migration filename to number + slug, ignoring the letter suffix."""
    return _LETTER_SUFFIX.sub(r"\1_", filename.strip()).lower()


def migration_slug(filename: str) -> str:
    """Drop the ordinal entirely, leaving the slug that says what the file does."""
    return _ORDINAL.sub("", filename.strip()).lower()


def find_renamed_migrations(applied: Collection[str], on_disk: Collection[str]) -> list[tuple[str, str]]:
    """Pair each file that is not recorded with the older name it was already applied under.

    Returns [(applied_as, on_disk_name), …] sorted by the on-disk name. A file that is already recorded, or that has
    no already-applied sibling, is absent.

    Two passes, in this order.

    1. **Same number, same slug**: `042a_…` beside `042_…`, a collision fixed by appending or dropping a letter.
    2. **Same slug, any number**: the file moved to a different ordinal, so pass 1 is blind to it.

    Pass 2 is deliberately narrow. Three conditions, all required:

      * the already-applied name is **gone from disk**. A move is not a copy; if both names are still shipped they
        are two different migrations.
      * exactly **one** applied name carries that slug, and
      * exactly **one** file that is not recorded carries it.

    Ambiguity therefore leaves the file unpaired. That is the safe direction: a file reported as missing stops the
    start and names it, while a wrong pair would count a migration that never ran as applied.
    """
    applied = set(applied)
    on_disk = set(on_disk)

    by_key: dict[str, list[str]] = {}
    for name in applied:
        by_key.setdefault(migration_key(name), []).append(name)

    # Only a row whose file has disappeared can be the left-hand side of a move,
    # and only a file with no row can be its right-hand side.
    moved_from: dict[str, list[str]] = {}
    for name in applied - on_disk:
        moved_from.setdefault(migration_slug(name), []).append(name)
    moved_to: dict[str, list[str]] = {}
    for name in on_disk - applied:
        moved_to.setdefault(migration_slug(name), []).append(name)

    pairs = []
    for name in sorted(on_disk):
        if name in applied:
            continue
        siblings = sorted(by_key.get(migration_key(name), []))
        if siblings:
            pairs.append((siblings[0], name))
            continue
        candidates = moved_from.get(migration_slug(name), [])
        if len(candidates) == 1 and len(moved_to.get(migration_slug(name), [])) == 1:
            pairs.append((candidates[0], name))
    return pairs


def match_names(applied: Collection[str], shipped: Collection[str]) -> tuple[set[str], set[str]]:
    """The files of ``shipped`` that ``applied`` stands for, and the names in it that stand for none.

    The answer a start of the previous method comes to when it rewrites the ledger and then repairs it; nothing is
    written here.
    """
    names = set(applied)
    for old, new, _recorded in planned_renames(names):
        names.discard(old)
        names.add(new)
    names.update(new for _old, new in find_renamed_migrations(names, shipped))
    present = names & set(shipped)
    # The repair adds the name of the file and leaves the older one, which is then no unknown file.
    unknown = {name for name in names - present
               if present.isdisjoint(new for _old, new in find_renamed_migrations({name}, shipped))}
    return present, unknown
