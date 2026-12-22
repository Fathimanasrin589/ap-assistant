"""Export the CanonicalAPInvoice contract as JSON Schema under ``schemas/``.

The files are committed: they are the hand-off to the AP Invoice Extractor project. CI runs
``--check`` and fails when the models changed without regenerating (schema drift).
Copied from recon-assistant's ``recon_core.schema``.

Usage (from the repository root)::

    uv run ap-schema --write      # regenerate schemas/*.json
    uv run ap-schema --check      # exit 1 if the committed files are stale
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from ap_core import CANONICAL_SCHEMA_VERSION
from ap_core.model import CanonicalAPInvoice

_MAJOR = CANONICAL_SCHEMA_VERSION.split(".")[0]

#: file name -> model. Names carry the contract's major version.
SCHEMAS: dict[str, type[BaseModel]] = {
    f"canonical_ap_invoice.v{_MAJOR}.schema.json": CanonicalAPInvoice,
}


def render(model: type[BaseModel]) -> str:
    schema: dict[str, Any] = model.model_json_schema(mode="validation")
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"urn:ap-assistant:{model.__name__}:v{CANONICAL_SCHEMA_VERSION}",
        **schema,
    }
    return json.dumps(schema, indent=2, ensure_ascii=False) + "\n"


def stale_files(schema_dir: Path) -> list[str]:
    """Names of schema files that are missing or differ from the current models."""
    stale = []
    for name, model in SCHEMAS.items():
        path = schema_dir / name
        if not path.exists() or path.read_text(encoding="utf-8") != render(model):
            stale.append(name)
    return stale


def write_all(schema_dir: Path) -> None:
    schema_dir.mkdir(parents=True, exist_ok=True)
    for name, model in SCHEMAS.items():
        (schema_dir / name).write_text(render(model), encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="regenerate the schema files")
    mode.add_argument("--check", action="store_true", help="fail if schema files are stale")
    parser.add_argument("--dir", type=Path, default=Path("schemas"), help="default: ./schemas")
    args = parser.parse_args(argv)

    if args.write:
        write_all(args.dir)
        sys.stdout.write(f"wrote {len(SCHEMAS)} schema file(s) to {args.dir}\n")
        return 0

    stale = stale_files(args.dir)
    if stale:
        sys.stderr.write(
            "Schema drift: regenerate with `uv run ap-schema --write` and commit.\n"
            + "".join(f"  - {name}\n" for name in stale)
        )
        return 1
    sys.stdout.write("schemas are up to date\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
