Independent architecture review: link to the review note or approving review (required for contract changes or changes under `datamimic_ce/`).

Architecture check: `make architecture-check` requires a successful native ArchKeel verdict. FAIL, UNKNOWN and command failures fail the check.

Equivalence classes: list the input classes and boundary values of the changed behavior (valid, invalid, empty, missing, duplicate, min-1, min, max, max+1). Name each class you leave out and say why.

- [ ] Each DSL case links to a standalone, checked-in DATAMIMIC XML descriptor and the functional, integration or end-to-end test that runs it.
- [ ] A negative control shows that the check can fail for the stated reason.
