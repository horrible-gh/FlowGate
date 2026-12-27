"""The API routers of the application and the order they are mounted in."""
from fastapi import FastAPI
from config import settings
from flowgate.account.identity.auth.routes import router as _auth_router
from flowgate.workspace.document.core.routes import router as _documents_router
from flowgate.workspace.conversation.turns.document_routes import router as _conversation_turns_router
from flowgate.workspace.conversation.media.image_routes import router as _message_image_router
from flowgate.workspace.conversation.media.text_routes import router as _message_text_router
from flowgate.delivery.report.tr2.routes import router as _tr2_router
from flowgate.account.settings.system.routes import router as _settings_system_router
from flowgate.account.identity.users.routes import router as _settings_users_router
from flowgate.account.identity.users.system_users_routes import router as _system_users_router
from flowgate.account.identity.workspaces.routes import router as _workspaces_router
from flowgate.workspace.project.settings.routes import router as _settings_project_router
from flowgate.workspace.project.settings.env_vars_routes import router as _env_vars_commands_router
from flowgate.account.settings.ai.routes import router as _ai_settings_router
from flowgate.ai.evaluation.routes import router as _ai_evaluation_router
from flowgate.ai.providers.connection_test_routes import router as _ai_connection_test_router
from flowgate.ai.groups.routes import router as _ai_group_router
from flowgate.workspace.project.dashboard.ai_overview_routes import router as _ai_overview_router
from flowgate.account.identity.rbac.routes import router as _rbac_router
from flowgate.flow.workflow.pipeline.routes import router as _workflow_router
from flowgate.flow.workflow.pipeline.routes import rpc_router as _workflow_rpc_router
from flowgate.account.identity.tokens.routes import router as _token_router
from flowgate.workspace.document.inbox.routes import router as _inbox_router
from flowgate.workspace.project.listing.routes import router as _list_router
from flowgate.interaction.help.routes import router as _help_router
from flowgate.workspace.document.core.v1_routes import router as _document_router
from flowgate.workspace.project.projects.routes import router as _project_router
from flowgate.workspace.project.flows.routes import router as _group_router
from flowgate.infra.events.sse_routes import router as _sse_router
from flowgate.workspace.question.qa_routes import router as _qa_router
from flowgate.workspace.question.tapi_routes import router as _q_tapi_router
from flowgate.flow.workflow.head_routes import router as _workflow_head_router
from flowgate.flow.workflow.decision.routes import router as _workflow_decision_router
from flowgate.workspace.project.modules.routes import router as _module_router
from flowgate.app.http.legacy_misc_routes import router as _legacy_misc_router
from flowgate.workspace.project.tree.routes import router as _tree_router
from flowgate.app.http.client_report_routes import router as _client_report_router
from flowgate.app.http.capability_routes import router as _capability_router
from flowgate.workspace.project.tree.file_transfer_routes import router as _file_transfer_router
from flowgate.workspace.project.projects.slug_routes import router as _slug_router
from flowgate.workspace.project.dashboard.routes import router as _dashboard_router
from flowgate.ai.source.tools.routes import router as _remote_router
from flowgate.delivery.verify.runs.routes import router as _test_run_router
from flowgate.flow.card.scenario.routes import router as _test_scenario_router
from flowgate.flow.card.document_edit.agent.scenario_routes import router as _scenario_save_router
from flowgate.ai.invoke.routes import router as _ai_invoke_router
from flowgate.ai.providers.engine_recipe_routes import router as _engine_recipe_router
from flowgate.delivery.gate.git_routes import router as _git_router
from flowgate.workspace.conversation.turns.routes import router as _conversation_worker_router
from flowgate.interaction.chat.runtime.settings_routes import router as _chat_settings_router
# the v0.2 Conversation contract (server/flowgate).
from flowgate.interaction.chat.session.routes import router as _conversation_router
from flowgate.interaction.chat.edge.allowance_routes import router as _edge_allowance_router
# the v0.2 card (Node) run settings (server/flowgate/flow/card/settings).
from flowgate.flow.card.settings.routes import router as _card_settings_router
from flowgate.ai.roles.routes import router as _ai_roles_router
# a card line's write and the v0.2 card memos (server/flowgate/flow/card/documents, card_memos).
from flowgate.flow.card.documents.routes import router as _card_documents_router
from flowgate.flow.card.document_edit.routes import router as _card_document_edit_router
from flowgate.flow.graph.read.routes import router as _ai_graph_read_router
from flowgate.interaction.chat.control.routes import router as _chat_control_router
from flowgate.flow.card.memos.routes import router as _card_memos_router
from flowgate.flow.card.merge.routes import router as _card_merge_router
# card commit reflections (read-only).
from flowgate.delivery.report.reflection.routes import router as _card_reflections_router
# the Graph Time Machine (server/flowgate/flow/graph/time_machine).
from flowgate.flow.graph.time_machine.routes import router as _graph_time_machine_router
# the confirm gate decision history (server/flowgate/delivery/gate/decisions).
from flowgate.delivery.gate.decisions.routes import router as _gate_decisions_router
from flowgate.interaction.chat.runtime.command_routes import router as _chat_command_router
# AI attachment upload requests, the user side (decision, preview, settings).
from flowgate.workspace.document.attachments.requests.routes import router as _attachment_request_router
# a chat AI's self-check of test cases (the chat AI asks, the person who called it decides).
from flowgate.interaction.chat.runtime.case_self_check_routes import router as _case_self_check_router
# chat AI evidence delete requests (the chat AI asks, a person decides in the chat).
from flowgate.interaction.chat.runtime.evidence_delete_routes import router as _evidence_delete_request_router
from flowgate.account.settings.ui.routes import router as _ui_settings_router
# the signed-in account's chat quick messages (/me/quick-messages), shared by every project.
from flowgate.account.settings.quick_messages.routes import router as _quick_messages_router
from flowgate.workspace.tools.routes import router as _tools_router
from flowgate.workspace.voice.routes import router as _voice_router
from flowgate.workspace.voice.stream_routes import router as _voice_stream_router
# the Designer terminal: admin-only shell on the server PC.
from flowgate.workspace.terminal.routes import router as _terminal_router
from flowgate.workspace.conversation.media.audio_routes import router as _message_audio_router
from flowgate.delivery.report.self_check.routes import router as _self_check_router
from flowgate.delivery.report.self_check.card_routes import router as _self_check_card_router
from flowgate.delivery.report.self_check.routes import draft_router as _self_check_draft_router
from flowgate.delivery.report.self_check.routes import group_router as _self_check_group_router
from flowgate.delivery.report.self_check.routes import recovery_router as _self_check_recovery_router
from flowgate.ai.agents.routes import router as _agent_router
from flowgate.ai.agents.job_routes import router as _agent_job_router
from flowgate.flow.graph.http.canvas_routes import router as _graph_canvas_router
from flowgate.flow.graph.http.graph_routes import router as _graph_definition_router
from flowgate.flow.graph.http.run_routes import router as _graph_run_router

CONTEXT = settings.CONTEXT


def include_routers(app: FastAPI) -> None:
    # Legacy login/register endpoints removed — replaced by /flowgate/auth/login (B001 fix)
    # app.include_router(login.router, prefix=f"{CONTEXT}/login", tags=["Login"])
    # app.include_router(logout.router, prefix=f"{CONTEXT}/logout", tags=["Logout"])
    # app.include_router(register.router, prefix=f"{CONTEXT}/register", tags=["Register"])
    app.include_router(_auth_router, prefix=f"{CONTEXT}/auth", tags=["Auth"])
    app.include_router(_workflow_rpc_router, prefix=f"{CONTEXT}", tags=["Workflow"])
    app.include_router(_documents_router, prefix=f"{CONTEXT}/api/v1", tags=["Documents"])
    app.include_router(_conversation_turns_router, prefix=f"{CONTEXT}/api/v1", tags=["Documents"])
    app.include_router(_message_image_router, prefix=f"{CONTEXT}/api/v1")
    app.include_router(_message_text_router, prefix=f"{CONTEXT}/api/v1")
    app.include_router(_tr2_router, prefix=f"{CONTEXT}/api/v1", tags=["Documents"])
    app.include_router(_settings_system_router, prefix=f"{CONTEXT}/api/v1", tags=["SystemSettings"])
    app.include_router(_settings_users_router, prefix=f"{CONTEXT}/api/v1", tags=["UserAdmin"])
    app.include_router(_system_users_router, prefix=f"{CONTEXT}/api/v1", tags=["SystemUsers"])
    app.include_router(_workspaces_router, prefix=f"{CONTEXT}/api/v1", tags=["Workspaces"])
    app.include_router(_settings_project_router, prefix=f"{CONTEXT}/api/v1", tags=["ProjectSettings"])
    app.include_router(_env_vars_commands_router, prefix=f"{CONTEXT}/api/v1", tags=["EnvVarsCommands"])
    app.include_router(_ai_settings_router, prefix=f"{CONTEXT}/api/v1", tags=["AiSettings"])
    app.include_router(_ai_evaluation_router, prefix=f"{CONTEXT}/api/v1", tags=["AiEvaluation"] )
    app.include_router(_ai_connection_test_router, prefix=f"{CONTEXT}/api/v1", tags=["AiConnectionTest"])
    app.include_router(_ai_group_router, prefix=f"{CONTEXT}/api/v1", tags=["AiGroups"])
    app.include_router(_ai_overview_router, prefix=f"{CONTEXT}/api/v1", tags=["AiOverview"])
    app.include_router(_rbac_router, prefix=f"{CONTEXT}/rbac", tags=["RBAC"])
    app.include_router(_workflow_router, prefix=f"{CONTEXT}", tags=["Workflow"])
    app.include_router(_token_router, prefix=f"{CONTEXT}", tags=["TokenIssue"])
    app.include_router(_inbox_router, prefix=f"{CONTEXT}", tags=["Inbox"])
    app.include_router(_list_router, prefix=f"{CONTEXT}", tags=["OutboundList"])
    app.include_router(_help_router, prefix=f"{CONTEXT}", tags=["Help"])
    app.include_router(_document_router, prefix=f"{CONTEXT}", tags=["OutboundDocument"])
    app.include_router(_self_check_router, prefix=f"{CONTEXT}", tags=["TR Self-check"] )
    app.include_router(_self_check_draft_router, prefix=f"{CONTEXT}", tags=["TR Self-check"])
    app.include_router(_self_check_group_router, prefix=f"{CONTEXT}", tags=["TR Self-check"])
    app.include_router(_self_check_recovery_router, prefix=f"{CONTEXT}", tags=["TR Self-check"])
    app.include_router(_self_check_card_router, prefix=f"{CONTEXT}", tags=["TR Self-check"])
    app.include_router(_project_router, prefix=f"{CONTEXT}", tags=["OutboundProject"])
    app.include_router(_group_router, prefix=f"{CONTEXT}", tags=["OutboundGroup"])
    app.include_router(_sse_router, prefix=f"{CONTEXT}", tags=["SSE"])
    app.include_router(_qa_router, prefix=f"{CONTEXT}", tags=["QA"])
    app.include_router(_q_tapi_router, prefix=f"{CONTEXT}", tags=["QTapi"])
    app.include_router(_workflow_head_router, prefix=f"{CONTEXT}", tags=["WorkflowHead"])
    app.include_router(_workflow_decision_router, prefix=f"{CONTEXT}", tags=["WorkflowDecision"])
    app.include_router(_module_router, prefix=f"{CONTEXT}", tags=["Modules"])
    app.include_router(_legacy_misc_router, prefix=f"{CONTEXT}", tags=["LegacyMisc"])
    app.include_router(_tree_router, prefix=f"{CONTEXT}", tags=["Tree"])
    app.include_router(_client_report_router, prefix=f"{CONTEXT}", tags=["Tree"])
    app.include_router(_capability_router, prefix=f"{CONTEXT}", tags=["Capabilities"])
    app.include_router(_file_transfer_router, prefix=f"{CONTEXT}", tags=["FileTransfer"])
    app.include_router(_slug_router, prefix=f"{CONTEXT}", tags=["Slug"])
    app.include_router(_dashboard_router, prefix=f"{CONTEXT}", tags=["Dashboard"])
    app.include_router(_remote_router, prefix=f"{CONTEXT}", tags=["RemoteTool"])
    app.include_router(_test_run_router, prefix=f"{CONTEXT}", tags=["TestRun"])
    app.include_router(_test_scenario_router, prefix=f"{CONTEXT}", tags=["TestScenario"])
    app.include_router(_scenario_save_router, prefix=f"{CONTEXT}", tags=["TestRun"])
    app.include_router(_ai_invoke_router, prefix=f"{CONTEXT}", tags=["AiInvoke"])
    app.include_router(_engine_recipe_router, prefix=f"{CONTEXT}", tags=["EngineRecipes"])
    app.include_router(_git_router, prefix=f"{CONTEXT}", tags=["Git"])
    app.include_router(_conversation_worker_router, prefix=f"{CONTEXT}", tags=["Conversation"])
    app.include_router(_chat_settings_router, prefix=f"{CONTEXT}/api/v1", tags=["ChatSettings"])
    app.include_router(_conversation_router, prefix=f"{CONTEXT}/api/v1", tags=["Conversation"])
    app.include_router(_edge_allowance_router, prefix=f"{CONTEXT}/api/v1", tags=["Conversation"])
    # registered after the v0.2 Conversation router, which serves the same
    # /chat-commands and /chat-activity paths first.
    app.include_router(_chat_command_router, prefix=f"{CONTEXT}/api/v1", tags=["ChatCommands"])
    app.include_router(_ui_settings_router, prefix=f"{CONTEXT}/api/v1", tags=["UiSettings"])
    app.include_router(_quick_messages_router, prefix=f"{CONTEXT}/api/v1", tags=["QuickMessages"])
    app.include_router(_tools_router, prefix=f"{CONTEXT}/api/v1")
    app.include_router(_voice_router, prefix=f"{CONTEXT}/api/v1")
    app.include_router(_voice_stream_router, prefix=f"{CONTEXT}/api/v1")
    app.include_router(_terminal_router, prefix=f"{CONTEXT}", tags=["Terminal"])
    app.include_router(_message_audio_router, prefix=f"{CONTEXT}/api/v1")
    app.include_router(_attachment_request_router, prefix=f"{CONTEXT}/api/v1", tags=["AttachmentRequests"])
    app.include_router(_evidence_delete_request_router, prefix=f"{CONTEXT}/api/v1", tags=["EvidenceDeleteRequests"])
    app.include_router(_case_self_check_router, prefix=f"{CONTEXT}/api/v1", tags=["CaseSelfChecks"])
    app.include_router(_agent_router, prefix=f"{CONTEXT}/api/v1", tags=["Agents"])
    app.include_router(_agent_job_router, prefix=f"{CONTEXT}/api/v1", tags=["AgentJobs"])
    app.include_router(_graph_canvas_router, prefix=f"{CONTEXT}", tags=["GraphCanvas"])
    app.include_router(_graph_definition_router, prefix=f"{CONTEXT}", tags=["GraphDefinition"])
    app.include_router(_graph_run_router, prefix=f"{CONTEXT}", tags=["GraphRun"])
    app.include_router(_card_settings_router, prefix=f"{CONTEXT}", tags=["CardSettings"])
    app.include_router(_ai_roles_router, prefix=f"{CONTEXT}", tags=["AiSettings"])
    app.include_router(_card_documents_router, prefix=f"{CONTEXT}", tags=["CardDocuments"])
    app.include_router(_card_document_edit_router, prefix=f"{CONTEXT}", tags=["CardDocumentEdit"])
    app.include_router(_ai_graph_read_router, prefix=f"{CONTEXT}", tags=["AiGraphRead"])
    # chat control tower stage 1 (CLI chat: place work cards, start the Flow's run).
    app.include_router(_chat_control_router, prefix=f"{CONTEXT}", tags=["ChatControl"])
    app.include_router(_card_memos_router, prefix=f"{CONTEXT}", tags=["CardMemos"])
    app.include_router(_card_merge_router, prefix=f"{CONTEXT}", tags=["CardMerge"])   # 
    app.include_router(_card_reflections_router, prefix=f"{CONTEXT}", tags=["CardReflections"])
    app.include_router(_graph_time_machine_router, prefix=f"{CONTEXT}", tags=["GraphTimeMachine"])
    app.include_router(_gate_decisions_router, prefix=f"{CONTEXT}", tags=["GateDecisions"])
