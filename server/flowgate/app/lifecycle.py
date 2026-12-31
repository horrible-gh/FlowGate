"""Server bootstrap sequence (``run_all``, called on lifespan entry) and the steps it runs."""
import sys
import io
import threading
import time
import LogAssist.log as logger
import sqlalchemy as sa

from flowgate.infra.db import tables


def configure_console_encoding():
    """Force Windows console encoding to UTF-8."""
    if sys.platform == "win32":
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8")


def preload_singletons():
    """Pre-build heavy singletons — prevent delays during gameplay.
    """
    try:
        from flowgate.delivery.verify.runs import service as test_run_service

        test_run_service.startup()
    except Exception as exc:
        logger.warning(f"[startup] test-run worker bootstrap failed: {exc}")


def start_numbering_worker():
    """Start the worker of the numbering_jobs queue (``POST /projects/{id}/numbering/migrate`` only queues)."""
    try:
        from flowgate.workspace.project.numbering import jobs as numbering_jobs

        numbering_jobs.startup()
    except Exception as exc:
        logger.warning(f"[startup] numbering worker bootstrap failed: {exc}")


def migrate_rbac_0090():
    """Move the old grants into the fixed-role model once (rbac/migration_0090.py).

    Runs right after the singletons, before any other start step judges a permission. A
    completed, failed or interrupted migration does not run again here: a failure is only
    retried when a person runs `tools/rbac_migrate.py --retry`. Until the record says
    completed, the server refuses every non-administrator request, so a failure is logged as
    an error and the server still starts for administrators.
    """
    try:
        from flowgate.account.identity.rbac import migration_0090

        result = migration_0090.run()
        if result.get("status") == "completed" and not result.get("skipped"):
            logger.info(f"[startup] RBAC grant migration completed: {result.get('categories')}")
        elif result.get("claim_lost"):
            # another server on the same database took the record first and runs (or ran) it
            logger.info(f"[startup] RBAC grant migration is run by another server ({result.get('status')})")
        elif result.get("status") != "completed":
            logger.error(f"[startup] RBAC grant migration is {result.get('status')}: non-administrator "
                         f"requests are refused until `tools/rbac_migrate.py --retry` completes it "
                         f"({result.get('error') or 'see --status'})")
    except Exception as exc:
        logger.error(f"[startup] RBAC grant migration could not run: {exc}")


def recover_ai_invoke_leases():
    """task 1: clear AI-run group leases orphaned by a restart.

    Every lease still in the table when this runs belongs to a process that no
    longer exists (this process's live-run registry starts empty), so it is safe
    to reclaim unconditionally at this point in the bootstrap sequence.

    AI-run remote Jobs of the previous process go
    first -- an unclaimed one is cancelled, a claimed one is asked to stop, settled
    bodies (prompt/token, output) are scrubbed -- and every run whose remote Job is not
    settled yet is held: its group lease and Graph execution lease are left out of the
    reclaim below until the remote supervisor sees the Job settled.
    """
    try:
        from flowgate.ai.invoke.engine.providers import remote_supervisor

        held = remote_supervisor.startup_hold_remote_runs()
        if held:
            logger.info(f"[startup] holding restart recovery of {len(held)} run(s) with a live remote Job")
    except Exception as exc:
        logger.warning(f"[startup] remote AI Job recovery failed: {exc}")
    try:
        from flowgate.ai.invoke import service as ai_invoke_service

        reclaimed = ai_invoke_service.startup_recover_leases()
        if reclaimed:
            logger.info(f"[startup] reclaimed {reclaimed} orphaned AI-run lease(s)")
    except Exception as exc:
        logger.warning(f"[startup] AI-run lease recovery failed: {exc}")


def start_remote_ai_supervisor():
    """the periodic remote AI Job supervisor --
    stage limits without an Agent request, owner-loss / retrieval-deadline hand-over and
    scrub, token revocation retry, and resumption of restart-held recoveries."""
    try:
        from flowgate.ai.invoke.engine.providers import remote_supervisor

        remote_supervisor.start()
    except Exception as exc:
        logger.warning(f"[startup] remote AI Job supervisor start failed: {exc}")


def sweep_ai_run_scratches():
    """sweep run scratch after orphan leases have durable end records."""
    try:
        from flowgate.ai.invoke import service as ai_invoke_service

        projects = ai_invoke_service.startup_sweep_run_scratches()
        logger.info(f"[scratch sweep] swept AI-run scratch for {projects} project(s)")
    except Exception as exc:
        logger.warning(f"[scratch sweep] AI-run scratch sweep failed: {exc}")


def sweep_token_scratches(purge: bool = True):
    """Sweep token directories after orphan lease recovery; ``purge`` also drops expired token rows."""
    try:
        from flowgate.account.identity.tokens import scratch as token_scratch

        projects = token_scratch.startup_sweep()
        purged = token_scratch.purge_expired_rows() if purge else 0
        logger.info(f"[scratch sweep] swept token scratch for {projects} project(s); "
                    f"purged {purged} expired token row(s)")
    except Exception as exc:
        logger.warning(f"[scratch sweep] token scratch sweep failed: {exc}")


def sweep_attempt_workspaces():
    """Remove the worktrees of invalidated and ended card attempts."""
    try:
        from flowgate.flow.graph.run.execution import workspace

        workspace.cleanup_finished()
    except Exception as exc:
        logger.warning(f"[scratch sweep] attempt workspace sweep failed: {exc}")


def _sweep_scratches_in_background():
    """The bootstrap's AI-run -> Token scratch sweep order, on its own thread."""
    logger.info("[startup] scratch sweep thread started")
    try:
        sweep_ai_run_scratches()
        sweep_token_scratches()
    except Exception as exc:
        logger.warning(f"[startup] scratch sweep thread failed: {exc}")
        return
    logger.info("[startup] scratch sweep thread finished")


def start_scratch_sweeps():
    """start the scratch sweeps off the lifespan.

    Since 0090 the backlog of ReadOnly Git objects is really deleted, and deleting it
    inside the lifespan kept the port closed for minutes. One daemon thread runs the
    sweeps in their old order once lease recovery has returned; the token row purge
    still follows the token disk sweep. A thread that cannot start is only logged —
    the issue/admission sweeps and the next boot take over, never a synchronous fallback.
    """
    try:
        thread = threading.Thread(target=_sweep_scratches_in_background,
                                  name="startup-scratch-sweep", daemon=True)
        thread.start()
    except Exception as exc:
        logger.warning(f"[startup] scratch sweep thread could not start: {exc}")
        return None
    return thread


SWEEP_INTERVAL_SEC = 60 * 60
_periodic_sweeps: tuple[threading.Thread, threading.Event] | None = None


def _sweep_periodically(stop: threading.Event, interval: float):
    """AI-run scratch -> token scratch -> attempt worktrees, every ``interval`` until ``stop`` is set."""
    while not stop.wait(interval):
        for step in (sweep_ai_run_scratches, lambda: sweep_token_scratches(purge=False), sweep_attempt_workspaces):
            if stop.is_set():
                return
            try:
                step()
            except Exception as exc:
                logger.warning(f"[scratch sweep] periodic sweep step failed: {exc}")


def start_periodic_sweeps(interval: float = SWEEP_INTERVAL_SEC):
    """Sweep the temporary folders of every project while the server runs; the first pass is one interval away."""
    global _periodic_sweeps
    if _periodic_sweeps is not None:
        thread, stop = _periodic_sweeps
        if thread.is_alive() and not stop.is_set():
            return thread
    stop = threading.Event()
    try:
        thread = threading.Thread(target=_sweep_periodically, args=(stop, interval),
                                  name="periodic-scratch-sweep", daemon=True)
        thread.start()
    except Exception as exc:
        logger.warning(f"[startup] periodic scratch sweep could not start: {exc}")
        return None
    _periodic_sweeps = (thread, stop)
    return thread


def stop_periodic_sweeps():
    """Ask the periodic sweep to end; never waits for a pass in progress."""
    if _periodic_sweeps is not None:
        _periodic_sweeps[1].set()


def list_left_run_folders():
    """The run folders of every Flow (``run_folders``) that exist now, before this server starts a run of its own."""
    try:
        from flowgate.delivery.gate import run_folders
        from flowgate.workspace.project.repository import groups

        return run_folders.left_folders((row["project_id"], row["group_id"]) for row in groups.get_all_groups())
    except Exception as exc:
        logger.warning(f"[startup] left run folders could not be listed: {exc}")
        return []


def end_left_run_requests(folders):
    """Cancel the queue requests an earlier server registered for the listed run folders, so none starts again in a
    folder the cleanup deletes; answers the folders no request uses any more. A folder whose command is not proved
    ended stays for the next start.

    Runs after this server is registered (a dead owner is proved from then on) and before the command queue starts."""
    if not folders:
        return []
    try:
        from flowgate.infra.process import command_requests

        used = command_requests.cancel_in(folders)
    except Exception as exc:
        logger.warning(f"[startup] requests of left run folders could not be ended, the folders stay: {exc}")
        return []
    if used:
        logger.warning(f"[startup] {len(used)} left run folder(s) stay: their commands are not proved ended")
    return [folder for folder in folders if folder not in used]


def _remove_left_run_folders(folders):
    try:
        from flowgate.delivery.gate import run_folders

        removed = run_folders.remove_left(folders)
    except Exception as exc:
        logger.warning(f"[startup] left run folder cleanup failed: {exc}")
        return
    logger.info(f"[startup] removed {removed} of {len(folders)} left run folder(s)")


def start_left_run_folder_cleanup(folders):
    """Delete the listed run folders on their own daemon thread, off the lifespan; None when there is nothing to do.

    The document write gate must be registered first: a tree delete is refused without it."""
    if not folders:
        return None
    try:
        thread = threading.Thread(target=_remove_left_run_folders, args=(folders,),
                                  name="startup-run-folder-cleanup", daemon=True)
        thread.start()
    except Exception as exc:
        logger.warning(f"[startup] left run folder cleanup thread could not start: {exc}")
        return None
    return thread


def start_left_temp_folder_cleanup():
    """Delete what stopped server processes left in ``{storage}/runtime/server`` on its own daemon thread, off the
    lifespan.

    Only the folders of an owner whose OS file lock can be taken are deleted (``temp_root.remove_left``). The
    document write gate must be registered first: a tree delete is refused without it."""
    try:
        from flowgate.infra.storage import temp_root

        thread = threading.Thread(target=temp_root.remove_left, name="startup-temp-folder-cleanup", daemon=True)
        thread.start()
    except Exception as exc:
        logger.warning(f"[startup] left temp folder cleanup thread could not start: {exc}")
        return None
    return thread


def register_server_instance():
    """1a (L 2.26 steps 1~2): register this process before any lock recovery.

    Lock rows written from here on carry this instance id, so a later recovery can tell
    a dead owner's leftover from a live one. Failure keeps the old behaviour (rows are
    stamped NULL = owner unknown) and is only logged.
    """
    try:
        from flowgate.infra.git.locks import instance_registry

        instance_id = instance_registry.startup()
        logger.info(f"[startup] server instance registered: {instance_id}")
    except Exception as exc:
        logger.warning(f"[startup] server instance registration failed: {exc}")


def start_ai_run_ports():
    try:
        from flowgate.flow.graph.run import integration

        integration.register_ai_run_ports()
    except Exception as exc:
        logger.warning(f"[startup] AI run port registration failed: {exc}")


def recover_git_sessions():
    """Recover Self-check ownership before Git session recovery.

    Self-check protection lives on the Group's G row (0669 unit 4). A run whose
    protection could not be written there stays recovery_incomplete, which keeps the
    Group's G closed on its own (0669 unit 9c removed the old project lock row).

    queue runs hold no G. Recovery ends (or re-queues) the runs a dead process
    left executing; then the Self-check queue workers start and take the requests that
    stayed queued across the restart.
    """
    try:
        from flowgate.delivery.gate.merge import review as git_service
        from flowgate.delivery.report.self_check import service as tr_self_check_service

        tr_self_check_service.recover()
        git_service.startup_recovery()
    except Exception as exc:
        logger.warning(f"[startup] git session recovery failed: {exc}")
    try:
        from flowgate.delivery.gate.merge import resolver_continue

        resolver_continue.recover()     # Resume pending conflict resolutions after a restart.
    except Exception as exc:
        logger.warning(f"[startup] resolver continuation recovery failed: {exc}")
    try:
        from flowgate.delivery.report.self_check import queue as tr_self_check_queue

        if tr_self_check_queue.autostart_enabled():
            tr_self_check_queue.start()
    except Exception as exc:
        logger.warning(f"[startup] self-check queue start failed: {exc}")
    try:
        from flowgate.card_commands import engine as command_cards

        command_cards.cancel_left_requests()    # before the queue starts, so none starts again
    except Exception as exc:
        logger.warning(f"[startup] command card request cancel failed: {exc}")
    try:
        from flowgate.delivery.report.self_check import queue as tr_self_check_queue
        from flowgate.infra.process import command_queue

        if tr_self_check_queue.autostart_enabled():
            command_queue.start()           # requests queued across the restart run again
    except Exception as exc:
        logger.warning(f"[startup] command queue start failed: {exc}")


def start_attachment_requests():
    """AI attachment upload requests. An approval a dead process left
    half-way is put back to pending (an overwrite gets its previous bytes back), then expired
    requests / backups and orphaned staging folders are swept periodically -- all on a daemon
    thread, never blocking startup. Requests are NOT closed because their run ended: they wait
    for a person's decision until their own retention period ends."""
    try:
        from flowgate.workspace.document.attachments.requests import service as attachment_requests

        attachment_requests.start_background()
    except Exception as exc:
        logger.warning(f"[startup] attachment request sweep start failed: {exc}")


def recover_chat_commands():
    """chat command rows a dead server left open are closed, never resumed."""
    try:
        from flowgate.interaction.chat.runtime import command as chat_command_service

        closed = chat_command_service.recover()
        if closed:
            logger.info(f"[startup] closed {closed} interrupted chat command request(s)")
    except Exception as exc:
        logger.warning(f"[startup] chat command recovery failed: {exc}")
    try:
        # decide the conversation anchor of rows written before it
        # existed, and repair rows a failed reply-time re-anchor left at run_start; the
        # counts per state before/after are the backfill's audit trail.
        from flowgate.interaction.chat.runtime import activity_anchor as chat_activity_anchor_service

        report = chat_activity_anchor_service.backfill()
        if report["resolved"] or report["after"]["commands"]["pending"] or report["after"]["changes"]["pending"]:
            logger.info(f"[startup] chat activity anchor backfill: {report}")
    except Exception as exc:
        logger.warning(f"[startup] chat activity anchor backfill failed: {exc}")


def encrypt_ai_provider_keys():
    """move legacy plaintext ai_providers.api_key rows to AES-256-GCM.

    The column existed as plaintext for a long time, so shipping encryption alone would
    leave every already-registered provider key readable in the DB. Idempotent: a run
    with nothing left to do costs one SELECT.
    """
    try:
        from flowgate.ai.providers.repository import ai_providers as ai_providers_db

        migrated = ai_providers_db.encrypt_plaintext_api_keys()
        if migrated:
            logger.info(f"[startup] encrypted {migrated} plaintext AI provider api_key row(s)")
    except Exception as exc:
        logger.warning(f"[startup] AI provider api_key encryption failed: {exc}")


def check_agent_pepper():
    """name a missing FLOWGATE_AGENT_PEPPER at boot instead of at the first 503.

    Without it every Agent token issue / enrollment / heartbeat answers 503. When live
    Agent credentials exist the original value was lost: say that it must be restored
    by hand, since a new one never authenticates them. Never logs the value itself.
    """
    import os
    if os.environ.get("FLOWGATE_AGENT_PEPPER"):
        return
    message = ("[startup] FLOWGATE_AGENT_PEPPER is not set: Agent token issue, enrollment and "
               "heartbeat answer 503 until it is configured (server/.env or the container secrets) "
               "and the server restarts.")
    try:
        from flowgate.infra.db.connection import get_store
        row = get_store()._fetch_one(
            sa.select(sa.func.count().label("n")).select_from(tables.agent_credentials)
            .where(tables.agent_credentials.c.revoked_at.is_(None)))
        live = int((row or {}).get("n") or 0)
        if live:
            message += (f" {live} registered Agent credential(s) exist: restore the ORIGINAL value "
                        "(manual recovery) — a newly generated one will not authenticate them.")
    except Exception as exc:
        message += f" (registered Agent check failed: {type(exc).__name__})"
    logger.warning(message)


def record_deployment():
    """durable SHA/version/JST process-start marker."""
    try:
        from flowgate.account.settings.system.service import record_deployment_started
        record_deployment_started()
    except Exception as exc:
        logger.warning(f"[startup] deployment marker failed: {exc}")


# the directory Source Bundle kept its Bundles and AI Scratch copies in,
# under every storage root. Its DB rows went with migration 140.
RETIRED_SOURCE_BUNDLE_DIR = "source-bundles"


def _storage_roots() -> set:
    """Every configured storage root, each collected on its own.

    Not the effective root: FLOWGATE_STORAGE_DIR shadows the system setting, the default
    and every project override in get_storage_root(), yet a store left under any of them
    from before the location changed still has to go.
    """
    import os
    from pathlib import Path
    from flowgate.infra.storage import paths as storage_paths

    roots = {storage_paths.default_storage_root()}
    env = os.environ.get("FLOWGATE_STORAGE_DIR", "").strip()
    if env:
        roots.add(Path(env))
    system_root = storage_paths._system_storage_root_value()
    if system_root:
        roots.add(Path(system_root))
    try:
        from flowgate.workspace.project.repository import projects as db_projects
        for row in db_projects.list_projects():
            override = storage_paths._project_override_value(row.get("project_id"))
            if override:
                roots.add(Path(override))
    except Exception as exc:
        logger.warning(f"[startup] project storage roots unavailable: {exc}")
    return roots


def remove_retired_source_bundle_storage(roots=None) -> list:
    """Delete the retired Source Bundle store once; later boots find nothing and do nothing.

    A link in place of the directory is left alone (never followed into another tree).
    Returns the directories removed.
    """
    import shutil
    from pathlib import Path

    removed = []
    for root in (roots if roots is not None else _storage_roots()):
        target = Path(root) / RETIRED_SOURCE_BUNDLE_DIR
        try:
            if target.is_symlink() or not target.is_dir():
                continue
            shutil.rmtree(target)
            removed.append(target)
            logger.info(f"[startup] removed retired Source Bundle storage: {target}")
        except Exception as exc:
            logger.warning(f"[startup] retired Source Bundle storage cleanup failed for {target}: {exc}")
    return removed


def recover_ai_evaluations():
    # ai_evaluation_runs = AI connection tests, ai_evaluations = judge-scored AI Evaluations
    #. No worker of the previous process can still own either.
    from flowgate.ai.evaluation.repository import ai_evaluation_runs, ai_evaluations
    for label, repo in (("AI connection tests", ai_evaluation_runs), ("AI evaluations", ai_evaluations)):
        try:
            reclaimed = repo.recover_orphans()
            if reclaimed:
                logger.info(f"[startup] failed {reclaimed} orphaned {label}")
        except Exception as exc:
            logger.warning(f"[startup] {label} recovery failed: {exc}")

def start_conversation_integration():
    """composition root of the Conversation
    contract. Connects its chat run hook handlers to the AI invoke / conversation turn
    ports, then closes command requests a previous process left open (cancelled with
    chat_command_server_restarted, never resumed) and repairs activity anchors."""
    try:
        from flowgate.interaction.chat.session import integration

        integration.register()
    except Exception as exc:
        logger.warning(f"[startup] conversation integration registration failed: {exc}")
        return
    try:
        report = integration.recover_on_startup()
        if report["commands_closed"] or report["anchors_moved"]:
            logger.info(f"[startup] conversation recovery: {report}")
    except Exception as exc:
        logger.warning(f"[startup] conversation recovery failed: {exc}")


def start_card_document_integration():
    """composition root of the card documents. Connects
    ``flowgate.flow.card.documents`` to the Graph workflow's card document ports (draft save, Canvas
    read, run step, R↔B root conversion). Unregistered, a card simply has no document lines."""
    try:
        from flowgate.flow.card.documents import integration

        integration.register()
    except Exception as exc:
        logger.warning(f"[startup] card document integration registration failed: {exc}")


def register_document_write_gate():
    """Connect the card document edit ports, the document write gate among them.

    Runs before every step that starts a worker, a sweep or a recovery: each of them deletes folders
    through the gate, and without it a delete is refused (409 ``card_document_edit_required``). It only
    registers handlers. A failure stops the start: nothing could be written or deleted without the gate."""
    from flowgate.flow.card.document_edit import integration

    integration.register()


def start_card_settings_integration():
    """composition root of the card run settings. Connects
    ``flowgate.flow.card.settings`` to the Graph workflow's card settings port (node dispatch).
    Unregistered, a node starts with its assignee AI and the engine defaults, as before."""
    try:
        from flowgate.flow.card.settings import integration

        integration.register()
    except Exception as exc:
        logger.warning(f"[startup] card settings integration registration failed: {exc}")


def start_card_completion_integration():
    """composition root of the v0.2 card completion. Connects
    ``flowgate.flow.card.completion`` to the Graph workflow's card completion ports: a node's ``review -> done`` follows its
    completion record only (a person's v0.1 approval of the document completes no node), and the done turns the record
    applied. Also marks when the service was installed (an existing run's approved result reads as complete).
    (T-3): it also answers the card's required outputs (``pending_outputs``), the port that replaced
    the removed card approval's (``start_card_approval_integration`` is gone with it).
    Unregistered, nothing completes a node (the port answers no completion), so a failed registration fails the start
    instead of running the Graph with no completion source: the error is logged and raised."""
    try:
        from flowgate.flow.card.completion import integration

        integration.register()
    except Exception as exc:
        logger.error(f"[startup] card completion integration registration failed: {exc}")
        raise


def start_card_memo_integration():
    """composition root of the card memos. Connects
    ``flowgate.flow.card.memos`` to the AI mention builders' card memo port (a card's AI runs, the per-document AI
    invoke, the Q&A answer). Unregistered, every mention is what it was before the memos."""
    try:
        from flowgate.flow.card.memos import integration

        integration.register()
    except Exception as exc:
        logger.warning(f"[startup] card memo integration registration failed: {exc}")


def start_graph_policy_integration():
    """(R start, fork, join; the design): composition root of the Graph
    execution policies. Registers ``flowgate.flow.graph.policies`` as the decided rules of the Graph workflow's slots:
    ``start_node`` = ``root_start`` (a run opens the requirement / bug nodes with no incoming and an outgoing edge;
    an isolated node and a path they do not reach are left out), ``edge_condition`` / ``parallelism`` =
    ``fork_all`` / ``unbounded`` (every outgoing edge is followed, every reached node admitted) and ``join`` =
    ``and_all`` (a node with several incoming edges opens once, after every predecessor is approved).
    Unregistered, the four slots stay ``undecided``: a branch or a join is refused at confirmation and every run
    at start, as before. The other slots a run needs (``completion``, ...) are not decided here."""
    try:
        from flowgate.flow.graph.policies import integration

        integration.register()
    except Exception as exc:
        logger.warning(f"[startup] graph policy integration registration failed: {exc}")


def start_graph_validation_integration():
    """(CH; the design): composition root of the Graph pre-run validation.
    Registers ``flowgate.flow.graph.validation`` at the Graph workflow's validation port (``graph_service.check_draft``:
    draft validation and confirmation): an isolated node and a path not starting from a requirement / bug node
    are left out of a run (no issue), a left-out path joining the run path and a cycle are refused, a branch and
    an AND join are allowed with the policies above. Unregistered, the Graph workflow's own validator runs as
    before."""
    try:
        from flowgate.flow.graph.validation import integration

        integration.register()
    except Exception as exc:
        logger.warning(f"[startup] graph validation integration registration failed: {exc}")


def start_graph_run_integration():
    """(CH / 31 / 33; the design): composition root of the Graph run state.
    Registers ``flowgate.flow.graph.run`` at the Graph workflow's run state ports (``run_state_ports``): after a step a
    running run with no work going on opens what its step / full command may still open, else goes idle with its
    reason, and an idle run whose existing work goes on again is running again; the command a paused / idle run goes
    on with and a step's targets. Unregistered, the ports fail closed: a run step rolls back."""
    try:
        from flowgate.flow.graph.run import integration

        integration.register()
    except Exception as exc:
        logger.warning(f"[startup] graph run integration registration failed: {exc}")


def recover_graph_time_machine():
    """once the Graph ports are registered and before the Graph execution recovery replays
    anything, every unfinished Graph Time Machine operation (started, Git applied, partially failed) goes on from its
    journal: its interrupted Git step put back, its Git step resumed, then its DB step. Until it is finished the Flow
    refuses its run commands, edits and Time Machine requests, and no execution of it is requested, admitted or
    replayed, nor any integration woken or started."""
    try:
        from flowgate.flow.graph.time_machine.operation import recover

        recover()
    except Exception as exc:
        logger.warning(f"[startup] graph time machine recovery failed: {exc}")


def _repair_graph_drafts_in_background():
    """(CH), once the Graph ports are registered: the Flows left blocked before the fix.

    1. A draft that lost a card the run has opened since (``draft_restore.restore_all``: the card goes back into the
       draft, e.g. the earlier change, whose every save was refused).
    2. A bug / requirement Flow without its start card (``root_start.ensure_all``: e.g. the earlier change,
       flowgate.tr-update.0001); the cards already placed stay, no edge is made.
    3. a card's blank report draft a retry / restart left on no line (``lines.retire_orphan_drafts_all``) is
       superseded by the report its line shows.
    All are idempotent: a later boot finds nothing to do."""
    try:
        from flowgate.flow.graph.run.recovery import draft_restore
        fixed = draft_restore.restore_all()
        if fixed:
            logger.info(f"[startup] graph drafts given back their open cards: {fixed}")
    except Exception as exc:
        logger.warning(f"[startup] graph draft repair failed: {exc}")
    try:
        from flowgate.flow.graph.engine import root_start
        placed = root_start.ensure_all()
        if placed:
            logger.info(f"[startup] start cards placed: {placed}")
    except Exception as exc:
        logger.warning(f"[startup] start card placement failed: {exc}")
    try:
        from flowgate.flow.card.documents import lines
        failed: list[str] = []
        retired = lines.retire_orphan_drafts_all(failed)
        if retired:
            logger.info(f"[startup] orphan report drafts superseded: {retired}")
        if failed:
            logger.warning(f"[startup] orphan report draft cleanup failed for flows: {failed}")
    except Exception as exc:
        logger.warning(f"[startup] orphan report draft cleanup failed: {exc}")


def repair_graph_drafts():
    """Runs ``_repair_graph_drafts_in_background`` on its own daemon thread (never holds the lifespan)."""
    try:
        thread = threading.Thread(target=_repair_graph_drafts_in_background, name="startup-graph-draft-repair",
                                  daemon=True)
        thread.start()
    except Exception as exc:
        logger.warning(f"[startup] graph draft repair thread could not start: {exc}")
        return None
    return thread


def check_runtime_dependencies():
    """make dependency drift and pool shortfall loud.

    The pin check may raise ``runtime_checks.DependencyPinError`` — only when the operator
    set FLOWGATE_DEPENDENCY_PIN_POLICY=fail and a critical package is off-pin — and
    that refusal is deliberately not swallowed. The pool/budget report never raises.
    """
    import runtime_checks

    runtime_checks.check_dependency_pins(logger=logger)
    try:
        from config import DatabaseSetting, settings

        runtime_checks.check_database_pool(settings, DatabaseSetting().db_instance, logger=logger)
    except Exception as exc:
        logger.warning(f"[startup] db pool check failed: {exc}")


def recover_graph_runs():
    """Graph execution recovery. Its folder cleanup goes to a thread of its own (returned), so the port opens without
    waiting for it."""
    try:
        from flowgate.flow.graph.run.execution.service import recover as recover_graph_executions

        return recover_graph_executions(defer_cleanup=True)
    except Exception as exc:
        logger.warning(f"[startup] graph execution recovery failed: {exc}")
        return None


def run_all():
    """Run full bootstrap sequence (called on lifespan entry)."""
    configure_console_encoding()
    check_runtime_dependencies()
    record_deployment()
    from flowgate.infra.storage import src_layout_migration  # before any request or background work
    src_layout_migration.run()
    left_run_folders = list_left_run_folders()    # before the test-run worker and the command queue start
    register_document_write_gate()   # before the workers, sweeps and recoveries below that delete through it
    start_left_temp_folder_cleanup()
    preload_singletons()
    migrate_rbac_0090()
    start_ai_run_ports()             # before any recovery that can start the resolver continuation loop
    recover_ai_invoke_leases()
    start_scratch_sweeps()           # AI-run -> Token -> purge, never awaited here
    register_server_instance()
    left_run_folders = end_left_run_requests(left_run_folders)    # before the command queue starts them again
    recover_git_sessions()
    start_conversation_integration()
    start_card_document_integration()
    start_left_run_folder_cleanup(left_run_folders)    # after the requests that used the folders are ended
    start_card_settings_integration()
    start_card_completion_integration()
    start_card_memo_integration()
    start_graph_policy_integration()
    start_graph_validation_integration()
    start_graph_run_integration()
    # all Graph ports are ready; orphan AI lease recovery has already completed above
    # (the scratch sweep may still be running: the recovery reads DB state, not scratch, and
    # a replayed AI start only requests its project's sweep on its own thread - the earlier implementation).
    recover_graph_time_machine()     # before any replay of the Flow's executions
    recover_graph_runs()             # its folder cleanup is never awaited here
    repair_graph_drafts()            # after the Graph recovery, off the lifespan
    start_remote_ai_supervisor()     # after the Graph recovery it may resume
    encrypt_ai_provider_keys()
    check_agent_pepper()
    recover_ai_evaluations()
    remove_retired_source_bundle_storage()
    recover_chat_commands()
    start_attachment_requests()
    start_numbering_worker()
    from flowgate.workspace.voice.service import manager as voice_manager
    threading.Thread(target=voice_manager.startup, name="voice-startup", daemon=True).start()
    from flowgate.account.settings.system import help_build
    help_build.start()               # an update that only restarts the server gets its help site here
    start_periodic_sweeps()          # hourly temporary folder cleanup, off the lifespan
