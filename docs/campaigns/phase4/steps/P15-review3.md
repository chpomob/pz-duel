# P15 — Review round 3

Finding A4 concerns the commit subject, not `tests/conftest.py` or the network
guard's behavior. The original subject, `build: phase4 — ---`, omitted the
required scope, step identifier and descriptive title.

This documentation correction uses the subject permitted by P15-spec.md:

```text
docs(phase4): P15 — Block accidental external networking in the default suite
```

The correction is a new commit; the earlier build and fix commits remain in
history. No executable code or tests change, so the existing suite results are
unaffected and no additional test run is needed for this correction.
