"""Command card (node type ``exec``): the commands a person registers on a card and the record of each run.

The card is for follow-up work after a task (copying or backing up files, moving a built executable). It is not a
verification step: nothing here feeds a self-check count, a review or an approval.

    repository   the card's command list and its run records (migration 216)
    runner       runs one command list in order, with no shell and no AI
    service      read / replace the list, start a run, the Canvas summary
    engine       the Graph run's side: a card that opens starts its commands, their end completes the card
    routes       the HTTP adapter (a person's access token only)
"""
