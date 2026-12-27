from __future__ import annotations

import os
import sys

from sqlalchemy import delete, select

from app.core.config import get_settings
from app.core.db import admin_session
from app.models.entities import Business
from app.scripts.seed import seed_demo_data


def reset_demo_only(*, confirm: bool = False) -> dict:
    """Guarded reset strictly for demo workspaces (is_demo=True). Refuses to run in production."""
    settings = get_settings()
    if settings.app_env == "production" or not settings.enable_demo_mode:
        raise RuntimeError("Refused: reset_demo is strictly blocked outside demo mode.")
    if not confirm:
        raise RuntimeError("Refused: pass --confirm (or CONFIRM_DEMO_RESET=yes) to reset demo data.")

    with admin_session() as db:
        demo_ids = list(db.scalars(select(Business.id).where(Business.is_demo.is_(True))))
        if demo_ids:
            db.execute(delete(Business).where(Business.id.in_(demo_ids)))
            db.commit()

    return seed_demo_data()


if __name__ == "__main__":
    confirmed = "--confirm" in sys.argv or os.getenv("CONFIRM_DEMO_RESET") == "yes"
    result = reset_demo_only(confirm=confirmed)
    print(f"Demo data reset complete. Active demo stores: {[s['slug'] for s in result['stores']]}")
