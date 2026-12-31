"""Print a pseudonym secret and API keys as JSON. Used by setup_database.ps1; keys are shown once."""
import json
import secrets

from _bootstrap import ROOT  # noqa: F401
from vibro.security import ROLES, hash_key

keys = {r: f"vibro_{r}_{secrets.token_urlsafe(24)}" for r in ROLES}
print(json.dumps({"pseudonym_secret": secrets.token_hex(32), "keys": keys,
                  "hashes": {r: hash_key(k) for r, k in keys.items()}}))
