# Test Rules

Read the repository root `AGENTS.md` and `docs/architecture/` first.

- Tests are contracts: do not delete, skip, or weaken assertions to make CI pass.
- Every new Port/Adapter/Profile change needs a contract or regression test in the matching existing test area.
- Label evidence honestly: `Mock`/fixture tests are not real-device validation. Hardware evidence must name the device, port, command and observed result.
- Architecture boundary changes must update `tests/unit/architecture/test_import_boundaries.py`.
- There is no standing list of tolerated failures. The 14 "known failures" from 2026-11-03 were fixture and local-config issues; `docs/architecture/TEST_BASELINE.md` has recorded zero failures since 2026-11-13. A failure is "known" only when that file or the task's own record lists it for the tested SHA; report every other one, and never hide failures behind broad skips.
- Before declaring a work line done, run `make gate`: the CI `architecture` and `python-quality` commands in a clean worktree without credentials. Cite its summary line (`GATE_SHA=... GATE_RESULT=...`) as the evidence; anything it prints as NOT_RUN was not verified.
- For iOS hardware, follow `docs/ios-rig-playbook.md` and record the exact smoke/target.
