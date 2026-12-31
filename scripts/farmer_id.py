"""Turn an offline identifier (the consent-form serial number) into a pseudonymous farmer ID.

The identifier is typed at a hidden prompt and is neither stored nor printed.
Do not use Aadhaar numbers.
"""
import getpass
import sys

from _bootstrap import ROOT  # noqa: F401
from vibro.config import get_settings
from vibro.security import farmer_pseudonym

secret = get_settings().pseudonym_secret
if secret is None or not secret.get_secret_value():
    sys.exit("VIBRO_PSEUDONYM_SECRET is not set in .env")
try:
    print(farmer_pseudonym(getpass.getpass("Consent form serial number: "), secret.get_secret_value()))
except ValueError as e:
    sys.exit(f"error: {e}")
