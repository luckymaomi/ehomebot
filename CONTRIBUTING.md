# Contributing

## Before You Start

- Read `AGENTS.md` and `spec.md`. Read `plan.md` as the current task contract only when the owner explicitly enables professional mode.
- Target the `master` branch unless the owner explicitly names another branch.
- Open an issue or discussion before changing product boundaries.
- Never include secrets, private data, generated artifacts, or unrelated changes.

## Changes

- Keep each change focused on one current objective.
- Update implementation, tests, documentation, and configuration together.
- Do not add compatibility aliases or preserve behavior that is no longer current.

## Verification

```powershell
python -X utf8 main.py --check
python -X utf8 scripts/sync_protocol_docs.py --check
python -X utf8 -m compileall -q src tests scripts main.py
python -X utf8 -m unittest discover -s tests -p "test_*.py"
git diff --check
```

## Security

Do not disclose vulnerabilities in public issues. Follow `SECURITY.md`.
