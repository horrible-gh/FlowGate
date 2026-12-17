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

Import direction:

    runtime  <- everything          (runtime imports nothing from this package)
    oracle   <- everything but runtime
    review   never imports chain    (chain imports review)
    facade   is imported by nobody inside this package

Each module has its own globals and imports the names it uses.
"""
