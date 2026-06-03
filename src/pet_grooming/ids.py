"""Short human-ish IDs matching the styles already in the sheet
(e.g. ``LEADXAJI0Y``, ``PETZNBQH7``, ``APPT3D8W3Z``)."""
from __future__ import annotations

import secrets
import string

_ALPHABET = string.ascii_uppercase + string.digits


def new_id(prefix: str, length: int = 6) -> str:
    return prefix + "".join(secrets.choice(_ALPHABET) for _ in range(length))


def new_lead_id() -> str:
    return new_id("LEAD")


def new_pet_id() -> str:
    return new_id("PET")


def new_appt_id() -> str:
    return new_id("APPT")
