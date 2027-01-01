"""Check that every version declaration and a release tag agree.

Usage:
    python scripts/check_version.py
    python scripts/check_version.py --tag v1.0.1
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from release_common import version_metadata  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", default=None, help="Release tag to compare, e.g. v1.0.1")
    args = parser.parse_args(argv)
    try:
        values = version_metadata()
    except ValueError as exc:
        print(f"VERSION CHECK FAILED: {exc}", file=sys.stderr)
        return 1
    version = values["app.__version__"]
    for key, value in values.items():
        print(f"{key}: {value}")
    if args.tag is not None:
        expected_tag = f"v{version}"
        if args.tag.strip() != expected_tag:
            print(f"VERSION CHECK FAILED: tag {args.tag!r} != expected {expected_tag!r}", file=sys.stderr)
            return 1
        print(f"tag: {args.tag} matches v{version}")
    print(f"VERSION CHECK PASSED: {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
