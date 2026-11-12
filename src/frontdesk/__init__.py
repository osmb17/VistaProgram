"""CNStruct Automated Front Desk (foundation).

Turns contractor orders (email, message, phone transcript, CNStruct form) into
structured, human-approved drafts. Nothing here submits an order anywhere:
the only downstream adapter is a dry-run mock of Vista Steel's Pinnacle entry.

Modules:
    schema      typed order draft + field-level provenance
    parsers     deterministic text/form adapters + the extractor interface
    validation  deterministic validation rules (flags, never fixes)
    workflow    SQLite draft store, state machine, audit log, authorization
    pinnacle_mock  dry-run mapping to a PROPOSED Pinnacle entry format
    api         FastAPI router mounted under /api/v1/admin/frontdesk
"""
