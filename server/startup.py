"""Server bootstrap entry point. The sequence and its steps live in ``flowgate.app.lifecycle``."""
from flowgate.app.lifecycle import run_all

__all__ = ["run_all"]
