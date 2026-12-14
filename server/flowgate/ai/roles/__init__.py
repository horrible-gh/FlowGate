"""AI roles storage.

The storage layer of the role feature: account role defaults, card role slots and card init state
(``role_store``, migration 163), stage assignments (``assignment_store``, migration 164) and role invocation
records (``record_store``, migration 165). Each store tells on its own whether its tables exist (``available``),
so a DB with only some of the three migrations applied still works.

Only storage rows and statements live here. Role resolution, stage assignment, invocation recording policy
and API presentation belong to their respective service layers.
"""
