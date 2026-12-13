# Contributing

1. `make install` and `make test` (offline, ~2 s).
2. Keep `make lint typecheck test gate` green; the gate fails a PR that drops VeriGraph below
   `backend/evals/sla.json`.
3. New behaviour comes with a test; a new retrieval or verification idea comes with an eval run
   (`make eval PROFILE=ml`) and the numbers in the PR description.
4. UI changes follow `DESIGN.md`; colour appears only for machine states.
