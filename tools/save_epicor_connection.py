"""Save the Epicor connection for local use, without testing it (scripts such as step 0).

The tested way is the dev API's ``PUT /erp/connection`` (task #21, README).

Run it yourself, in your own terminal:  uv run python tools/save_epicor_connection.py

Asks for the user, password and API key without showing them, and stores them where
AP Assistant keeps them: the secrets in Windows Credential Manager (``ap-assistant/epicor``),
the rest in ``var/config/erp_connection.json`` (gitignored). Nothing secret is printed.
Defaults are the training system; override with --base-url / --company / --plant.
"""

from __future__ import annotations

import argparse
import getpass
from pathlib import Path

from pydantic import SecretStr

from ap_epicor.connection import ErpConnection, KeyringConnectionStore, StoredConnection

CONFIG_DIR = Path(__file__).resolve().parents[1] / "var" / "config"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--base-url", default="https://epicor-training.duckdns.org/server")
    parser.add_argument("--company", default="LB")
    parser.add_argument("--plant", default="MfgSys")
    args = parser.parse_args()

    user = input("Epicor user: ").strip()
    password = getpass.getpass("Password (hidden): ")
    api_key = getpass.getpass("API key (hidden): ").strip()
    connection = ErpConnection(
        base_url=args.base_url,
        company=args.company,
        plant=args.plant,
        username=user,
        api_key=SecretStr(api_key),
        password=SecretStr(password),
    )
    KeyringConnectionStore(CONFIG_DIR).save(StoredConnection(connection=connection))
    print("Saved: secrets in Windows Credential Manager (ap-assistant/epicor), the rest in var/.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
