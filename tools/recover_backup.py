"""Explicit, validated offline recovery; never starts an empty replacement store."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bansab.errors import BansabError
from bansab.storage import DEFAULT_DATA_PATH, recover_backup


def main(argv=None):
    parser = argparse.ArgumentParser(description="Validate or explicitly restore a Bansab backup. Close both application interfaces first.")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA_PATH, help="Target state JSON file")
    parser.add_argument("--backup", type=Path, required=True, help="Validated Release 1 backup to inspect")
    parser.add_argument("--apply", action="store_true", help="Prompt before replacing the target; preserve its current bytes")
    args = parser.parse_args(argv)
    try:
        result = recover_backup(args.data, args.backup)
        print(f"Valid backup: {result['phones']} phones, {result['sales']} sales, {result['users']} users.")
        print(f"Target: {args.data.expanduser().resolve()}")
        if not args.apply:
            print("Preview only. Add --apply to request explicit recovery.")
            return 0
        print("Recovery rolls all state back to this snapshot, including accounts and sales. Confirm the selected backup date and keep later transaction evidence.")
        if input("Type RESTORE to apply this backup: ") != "RESTORE":
            print("Recovery cancelled; no state changed.")
            return 0
        result = recover_backup(args.data, args.backup, confirmed=True)
        print("Recovery committed. Sign in using credentials valid in the restored snapshot.")
        if "preserved_path" in result:
            print("Pre-recovery bytes preserved:", result["preserved_path"])
        if "warning" in result:
            print(result["warning"])
        return 0
    except (BansabError, EOFError, KeyboardInterrupt) as error:
        print(str(error) or "Recovery cancelled.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
