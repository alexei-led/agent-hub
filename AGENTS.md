# Developing agent-hub

[Architecture](docs/architecture.md) maps the parts. `skills/` is for the agents that use the hub, not for you.

- `make fix` formats. `make all` must pass before you report. It needs `uv` and `npx`.
- The code runs on the Python 3.9 of macOS and has no dependencies. agterm hooks start it with that Python.
- Text that a user reads, on the page and in the documents, is Simplified Technical English. Show a flow as a diagram.
- The database has no migrations. A release that changes a table must add one.
- Few tests: one table for similar cases, only for a failure that other checks miss.
- Test with `AGENT_HUB_HOME` and `AGENT_HUB_CONFIG` set to temporary paths. The defaults are the tasks of the user.
- After a change to the page, look at it in light, dark and at the width of a phone.

## Git

- `make hooks` turns on the hooks: gitleaks before a commit, all checks before a push.
- `main` takes only pull requests. Add a line to `## Unreleased` in `CHANGELOG.md` if a user sees the change.

## Release

1. On a branch, run `python3 scripts/release.py prepare X.Y.Z`. Merge the pull request.
2. Sign and push the tag of the merge commit: `git tag -s vX.Y.Z -m vX.Y.Z COMMIT`, then `git push origin vX.Y.Z`.

The workflow checks the tag, runs all checks again and makes the GitHub release from the changelog. Then it tells `alexei-led/homebrew-tap` to update the formula. If the secret `TAP_GITHUB_TOKEN` is missing, the workflow shows a warning with the command to run.
