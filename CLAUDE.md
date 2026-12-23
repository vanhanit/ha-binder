# Binder for Home Assistant

A custom integration for [Binder](https://github.com/vanhanit/binder), installed with HACS.

## Rules

- This repository is public. No names, addresses, domains, space names or other data of any family, in code, tests, examples or pictures. Use `binder.example.com`.
- Spec first. `openapi/binder-v1.yaml` is a copy of Binder's specification. To use something new, copy the newer file, run `scripts/generate_client.py` and then implement. Never edit `custom_components/binder/api/`. Raise `MIN_API_VERSION` when something newer is needed.
- Write the test first. For a bug, first a test that fails because of it.
- No requirements in the manifest: HTTP goes through Home Assistant's session in `client.py`.
- Never log tokens, addresses, email addresses or document content.
- Nothing writes to Binder without a clear action of a person or their automation.
- A change of `strings.json` changes all of `translations/` (en, sv, fi) too.
- The workflows run only on machines of GitHub, never on an own one: anyone can open a pull request here.

## Checks before pushing

`ruff format --check . && ruff check . && mypy custom_components scripts && scripts/generate_client.py --check && pytest`

## Commits

Conventional and atomic: `type(scope): Why it was done`. One short line, no trailers. Releases are made by release-please.
