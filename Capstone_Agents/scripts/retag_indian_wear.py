"""One-off: rename items imported from shop links before Indian wear was read from the
title (a kurta stored as "Dress"). Items the user renamed are left alone.

Run from Capstone_Agents: .venv/bin/python scripts/retag_indian_wear.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from database import init_database  # noqa: E402
from services.wardrobe_service import retag_indian_wear_from_titles  # noqa: E402

if __name__ == "__main__":
    init_database()
    changed = retag_indian_wear_from_titles()
    for change in changed:
        print(f"{change['item_id']}: {change['old']} -> {change['new']}")
    print(f"{len(changed)} item(s) updated.")
