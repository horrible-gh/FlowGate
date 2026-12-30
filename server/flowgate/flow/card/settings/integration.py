"""Card settings port handlers: how the Graph workflow reaches this package.

``flowgate.flow.graph.ports.card_settings_ports`` defines the Graph's ports and
``flowgate.ai.invoke.run_end_hooks`` the AI invoke engine's run-end port; the composition
root (``startup.py``) calls :func:`register` once at startup.

    uses_ai          the effective execution assignment (explicit human stays human; default run cards use AI)
    run_settings     node dispatch: what a node's AI start takes from its card (``settings.run_settings``)
    result_type      result binding: the type an AI node's result is (``settings.result_type``)
    ai_working       node approval state: the node's AI run or the card's AI review still works (``review_stage``)
    instruction_document   the instruction stage: the card's instruction type and document, written or not
                     (``settings.instruction_document``, the earlier change the earlier implementation)
    approve_instruction    the instruction stage: the instruction's automatic approval (``review_stage``)
    on_run_ended     a run ended and released its lease: the card's instruction / review stage (``review_stage``)
    on_run_ending    a run is about to release its lease: the node this stage will follow stays worked on
                     (``review_stage``, the earlier change the earlier implementation)
    on_question_answered   a question was answered: the card whose AI asked it goes on after its last answer
                     (``question_wait``)
    token_step_type  the source tools' step type of a node token (``settings.token_step_type``)
    node_running     a card title save: the card is running (``run_reads.node_running``, the card settings lock;
                     T-B4b; actually running — an AI execution or its AI review, never open alone)
    node_running_cause   run read: the cause of the running lock (``run_reads``)
    person_result    result binding: a person's work plan result takes its card's review or automatic approval
                     (``review_stage``, the earlier change WP-4)
    approval_wait_reason   a run read: why the automatic approval of a node's result was not made (``auto_approval``,
                     B-2)
    reconcile_stage a run read / Resume: a lost run-end stage followed once (``review_stage``, the earlier change the earlier implementation B-3)
    intervention     the node judgement: ``needs_intervention`` / ``system_error`` of a card in review nothing completes
                     (``flowgate.flow.card.intervention.judge``, the earlier change the earlier implementation T-2)
    command_review   an explicit step / full command: a spent result review count of an AI card asked again for the
                     revision no review answered (``assigned_review.command_review``, the earlier change the earlier implementation)
    action_required  the node judgement / a run read: a card whose answers require a new attempt that was not opened
                     (``action_guard.node_reason``, the earlier change T3); ``stage_needs_dispatch`` answers
                     ``reopen_new_attempt`` for such an open card, so the explicit command opens it as a new attempt
    after_registration   the inbox's card title candidate of a registration (``flowgate.flow.card.identity.
                     node_title_hooks``): the Graph's AI naming applies it (``node_title_ai``, 0064 T-B4d)
"""
from __future__ import annotations

from flowgate.flow.graph.ports import card_settings_ports as ports
from flowgate.flow.graph.canvas import node_title_ai
from flowgate.ai.invoke import run_end_hooks as ai_run_end_hooks, worker_step_type_hooks
from flowgate.flow.card.identity import node_title_hooks

from flowgate.flow.card.settings import settings
from flowgate.flow.card.settings.runtime import run_reads, run_steps, auto_approval
from flowgate.flow.card.settings.wait import question as question_wait
from flowgate.flow.card.settings.review import stage as review_stage


def register() -> None:
    ports.register(ports.CARDS_CREATED, _cards_created)
    ports.register(ports.USES_AI, settings.uses_ai)
    ports.register(ports.RUN_SETTINGS, settings.run_settings)
    ports.register(ports.RESULT_TYPE, settings.result_type)
    ports.register(ports.AI_WORKING, review_stage.ai_working)
    ports.register(ports.INSTRUCTION_DOCUMENT, settings.instruction_document)
    ports.register(ports.APPROVE_INSTRUCTION, review_stage.approve_instruction)
    ports.register(ports.REVIEW_INSTRUCTION, review_stage.review_instruction)
    ports.register(ports.NODE_RUNNING, run_reads.node_running)
    ports.register(ports.NODE_RUNNING_CAUSE, run_reads.node_running_cause)
    ports.register(ports.PERSON_RESULT, review_stage.person_result)          # WP-4
    ports.register(ports.APPROVAL_WAIT_REASON, auto_approval.approval_wait_reason)   # B-2
    ports.register(ports.RECONCILE_STAGE, review_stage.reconcile)            # B-3
    from flowgate.flow.card.intervention import judge as intervention_judge      # (T-2)
    ports.register(ports.INTERVENTION, intervention_judge.intervention)
    from flowgate.flow.card.settings.stages import (
        manual as manual_stage,
        assignment as stage_assignment,
        view as stage_view,
    )  # (L-2)
    ports.register(ports.STAGE_DISPATCH, stage_assignment.dispatch_role_card)
    ports.register(ports.STAGE_RESULT_START, stage_assignment.result_stage_start)
    ports.register(ports.STAGE_NEEDS_DISPATCH, _needs_dispatch)
    ports.register(ports.STAGE_RETRY, stage_assignment.retry_target)
    ports.register(ports.STAGE_VIEW, stage_view.wire)
    ports.register(ports.STAGE_WAITS, stage_view.waits_on_person)
    ports.register(ports.INSTRUCTION_SAVED, manual_stage.instruction_saved)
    ports.register(ports.STAGE_FAILED, stage_assignment.start_failed)
    from flowgate.flow.card.settings.review import assigned as assigned_review  # A-4
    ports.register(ports.RESULT_REVIEW_PENDING, assigned_review.taken_review_pending)
    ports.register(ports.COMMAND_REVIEW, assigned_review.command_review)   # (Q #544)
    from flowgate.flow.card.settings.wait import action_guard  # 
    ports.register(ports.ACTION_REQUIRED, action_guard.node_reason)
    from flowgate.flow.card.settings.review import exhaustion as review_exhaustion
    ports.register(ports.UPSTREAM_NOTICE, review_exhaustion.upstream_notice)
    ai_run_end_hooks.register(ai_run_end_hooks.ON_RUN_ENDED, review_stage.on_run_ended)
    ai_run_end_hooks.register(ai_run_end_hooks.ON_RUN_ENDING, review_stage.on_run_ending)
    ai_run_end_hooks.register(ai_run_end_hooks.ON_QUESTION_ANSWERED, question_wait.on_question_answered)
    from flowgate.flow.card.settings import ts_code_first   # a TEST card's code run hands the card on at its end
    ai_run_end_hooks.register(ai_run_end_hooks.ON_TEST_CODE_RUN_ENDED, ts_code_first.after_code_run)
    ports.register(ports.CODE_RUN_WORKING, ts_code_first.working)   # its run is worked on while the code runs
    from flowgate.flow.card.settings import test_cycle
    ports.register(ports.TEST_RESULTS_IN, test_cycle.results_in)
    worker_step_type_hooks.register(worker_step_type_hooks.TOKEN_STEP_TYPE, settings.token_step_type)
    node_title_hooks.register(node_title_hooks.AFTER_REGISTRATION, node_title_ai.after_registration_title)


def _cards_created(group, user_id, nodes):
    from flowgate.ai.roles import card_init
    from flowgate.flow.card.settings import run_defaults

    card_init.cards_created(group, user_id, nodes, run_defaults.effective_in_guard, run_defaults.own_review_in_guard,
                            run_defaults.nearest)


def _needs_dispatch(ctx, row):
    """``stage_needs_dispatch``: None for a pre-feature attempt (the current judgement).

    an open card ``action_guard`` holds (its answers require a new attempt that was not opened)
    is ``reopen_new_attempt`` for any attempt — the explicit command opens it again as a new attempt (the existing
    replacement, judged again under its fence), never the same attempt dispatched again. A held card keeps its verdict."""
    from flowgate.flow.card.settings.wait import action_guard
    from flowgate.flow.card.settings.stages import assignment as stage_assignment  # noqa: PLC0415

    verdict = stage_assignment.needs_dispatch(ctx, row)
    if row.get("status") == "open" and row.get("node_key") not in run_steps.held_nodes(ctx.flow_id) \
            and action_guard.node_reason(ctx.flow_id, row) is not None:
        return stage_assignment.REOPEN_NEW_ATTEMPT
    return None if verdict == stage_assignment.LEGACY else verdict


def unregister() -> None:
    for name in ports.PORT_NAMES:
        ports.unregister(name)
    ai_run_end_hooks.unregister(ai_run_end_hooks.ON_RUN_ENDED)
    ai_run_end_hooks.unregister(ai_run_end_hooks.ON_RUN_ENDING)
    ai_run_end_hooks.unregister(ai_run_end_hooks.ON_QUESTION_ANSWERED)
    worker_step_type_hooks.unregister(worker_step_type_hooks.TOKEN_STEP_TYPE)
    node_title_hooks.unregister(node_title_hooks.AFTER_REGISTRATION)
