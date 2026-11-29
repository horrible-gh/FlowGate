"""Shared card document read/revision boundary (0127 L#1, P#1)."""
from flowgate.flow.card.document_edit.contracts import Actor, Origin, ReviseRequest, Outcome
from flowgate.flow.card.document_edit.write.revise import revise
from flowgate.flow.card.document_edit.read import read_card, snapshot

__all__ = ["Actor", "Origin", "ReviseRequest", "Outcome", "revise", "read_card", "snapshot"]
