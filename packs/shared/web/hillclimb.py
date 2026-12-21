"""Local token bridge for the Arthur-only embedded Hillclimb dashboard.

Strictly verifies the signed-in local account email is `arthur@powerset.co`
before returning the Powerset Auth0 access token from `.env` / credentials.
"""
from __future__ import annotations

from pathlib import Path

from packs.powerset.primitives.pull_runtime_keys.pull_runtime_keys import bearer_token
from packs.shared.web import account

HILLCLIMB_ALLOWED_EMAIL = "arthur@powerset.co"


def is_hillclimb_owner(email: object) -> bool:
    return isinstance(email, str) and email.strip().lower() == HILLCLIMB_ALLOWED_EMAIL


def embed_token(root: Path) -> dict[str, str]:
    """Return `{"access_token", "email"}` ONLY for `arthur@powerset.co`."""
    me = account.read(root)
    email = me.get("email")
    if not me.get("signed_in") or not is_hillclimb_owner(email):
        raise PermissionError("Hill climb is restricted to arthur@powerset.co.")
    token = bearer_token(root / ".env")
    return {"access_token": token, "email": str(email)}
