"""FlowGate server application package.

All server code lives here, grouped by domain (``account``, ``ai``, ``app``, ``delivery``,
``flow``, ``infra``, ``interaction``, ``shared``, ``workspace``); the legacy flow_gate tree
was moved into these packages. The AI invoke engine reaches the card handlers through
``flowgate.ai.invoke.chat_run_hooks`` handlers that the composition root registers.
"""
