"""The cards the server makes for source changes no card made: what an edit-mode chat committed, and a pull of the
upstream branch into the Flow branch. They are done from the moment they are put in, and no AI runs in them.

    split       the commits between two positions of the Flow branch, taken apart into cards
    placement   where a card goes on the first line, and a definition with it put in (pure)
    write       the card, its finished attempt and its ledger row, in the Flow guard
    late_root   the start card of a Flow whose first cards were these
    pending     what is still to be made, and what the Flow's next card waits for
    job         the ``source_card_create`` jobs: of a chat run that ended, and of each card
    entry       the two events that ask for cards: a chat run ended, the upstream branch was pulled
"""
