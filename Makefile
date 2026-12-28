# uv.lock pins the Python tools, and Dependabot updates them. Update the version of Biome by hand,
# here and in biome.json.
BIOME = npx --yes @biomejs/biome@2.6.12
SHELL_FILES = scripts/git-hooks/*

.PHONY: all check fix test hooks

all: check test

check:
	uv run ruff check --quiet .
	uv run ruff format --quiet --check .
	uv run pyright
	$(BIOME) check --error-on-warnings .
	uv run shellcheck $(SHELL_FILES)
	uv run shfmt -d $(SHELL_FILES)
	uv run actionlint
	uv run zizmor --offline --quiet --min-severity=medium .github

fix:
	uv run ruff check --fix .
	uv run ruff format .
	$(BIOME) check --write .
	uv run shfmt -w $(SHELL_FILES)

# The second run is on the Python that agterm uses for the hooks.
test:
	uv run pytest -q
	uv run --isolated --python 3.9 pytest -q

# Turns on scripts/git-hooks for this clone and its worktrees.
hooks:
	git config --local core.hooksPath scripts/git-hooks
