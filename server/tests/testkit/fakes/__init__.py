"""Stand-ins for the outer boundaries of the server.

Only these fixtures replace server attributes; a test file never does. The boundaries are:
AI provider / CLI execution (``ai``), git remote (``git_remote``), clock (``clock``),
storage folder (``storage``) and event delivery (``events``). A new boundary gets a module here.
"""
