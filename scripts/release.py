"""Release steps. The version is in agent_hub/__init__.py and nowhere else.

python3 scripts/release.py prepare X.Y.Z   on a release branch: set the version, date `## Unreleased`
python3 scripts/release.py notes vX.Y.Z    check tag = version = changelog, print the release notes

Changes local files only. Commit, merge, tag and push stay with the maintainer.
"""

import datetime
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = ROOT / "agent_hub/__init__.py"
CHANGELOG = ROOT / "CHANGELOG.md"


def section(title: str) -> str:
    """The body under the `## ` heading that matches the regex `title`, or nothing."""
    found = re.search(rf"^## {title}$\n(.*?)(?=^## |\Z)", CHANGELOG.read_text(), re.MULTILINE | re.DOTALL)
    return found[1].strip() if found else ""


def prepare(version: str) -> None:
    if not section("Unreleased"):
        sys.exit("CHANGELOG.md has no '## Unreleased' section with content")
    if section(rf"{re.escape(version)} \(.*\)"):
        sys.exit(f"CHANGELOG.md already has {version}")
    dated = f"## {version} ({datetime.date.today().isoformat()})"
    CHANGELOG.write_text(CHANGELOG.read_text().replace("## Unreleased", dated, 1))
    VERSION.write_text(f'__version__ = "{version}"\n')
    print(f"Set {version}. Next: make all, commit 'Release {version}', open the PR, merge,")
    print(f"then: git tag -s v{version} -m v{version} <merge commit> && git push origin v{version}")


def notes(tag: str) -> None:
    if f'"{tag[1:]}"' not in VERSION.read_text():
        sys.exit(f"tag {tag} is not the version in {VERSION.name}: {VERSION.read_text().strip()}")
    body = section(rf"{re.escape(tag[1:])} \(\d{{4}}-\d\d-\d\d\)")
    if not body:
        sys.exit(f"CHANGELOG.md has no dated section with content for {tag[1:]}")
    print(body)


STEPS = {"prepare": (prepare, r"\d+\.\d+\.\d+"), "notes": (notes, r"v\d+\.\d+\.\d+")}

if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in STEPS or not re.fullmatch(STEPS[sys.argv[1]][1], sys.argv[2]):
        sys.exit(__doc__)
    STEPS[sys.argv[1]][0](sys.argv[2])
