"""The edge level of a chat: how strictly the chat AI keeps to the order of a Flow's steps.

A person picks the level (``runtime.settings``); a chat call keeps the one its token was issued with (``calls``) and
gets that level's lines at the very end of its prompt (``section``). ``steps`` tells which step a Flow still misses,
``turn_view`` what the screen is told about an answer. The packages below reach these through
``flowgate.shared.ai_run_ports``.
"""
