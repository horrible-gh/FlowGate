"""The AI invoke engine, as real modules.

Module layout and responsibilities:

    runtime.py       parameters + the in-memory run registry + scratch
    oracle.py        completion probes + pure helpers
    admission.py     provider/lease/token/worktree policy + start_run
    providers/api.py HTTP/API transport
    providers/cli.py subprocess/CLI transport
    worker.py        provider-neutral execution: fallback, retry, tool dispatch
    finalize.py      judge, stop classification, persistence, payload
    chain.py         continuous chain: status/cancel/pause/resume, handoff
    review.py        the review/rework gate
    diagnostics.py   run history/status read models
    facade.py        the `ai_invoke_service` surface, re-exported name by name

Import direction, enforced by test_ai_invoke_package_graph_0501.py:

    runtime  <- everything          (runtime imports nothing from this package)
    oracle   <- everything but runtime
    review   never imports chain    (chain imports review)
    facade   is imported by nobody inside this package

This replaces the part-file assembly of 0497 -- which exec()'d one file's compiled
source into another module's globals() dict -- and the flat
`ai_invoke_*.py` siblings of 0501 T1-T5. Nothing here shares a globals() dict with
anything else, and no name arrives in a module without an import statement that names it.
"""
