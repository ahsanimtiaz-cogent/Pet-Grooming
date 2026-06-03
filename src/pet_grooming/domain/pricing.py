"""Quote math + service matching — pure functions over Service models.

Pricing model confirmed from the live sheet (verify_sheets.py):

    total = base_price * breed_multiplier * weight_multiplier

where ``breed_modifier_json`` maps a breed name to a multiplier
(``{"Poodle": 1.15}``) and ``weight_brackets_json`` is a list of
``{"min", "max", "mult"}`` brackets. Unknown breed/weight default to a 1.0
multiplier and surface a note so the agent can ask or suggest (Requirements
Case 3).
"""
from __future__ import annotations

import difflib
from typing import Any

from .models import Service


def _breed_multiplier(service: Service, breed: str | None) -> tuple[float, str | None]:
    if not breed or not service.breed_modifier:
        return 1.0, None
    b = breed.strip().lower()
    # exact-ish or substring match, case-insensitive ("Standard Poodle" -> "Poodle")
    for key, mult in service.breed_modifier.items():
        k = str(key).strip().lower()
        if k and (k == b or k in b or b in k):
            try:
                return float(mult), str(key)
            except (TypeError, ValueError):
                return 1.0, None
    return 1.0, None


def _weight_multiplier(service: Service, weight_kg: float | None) -> tuple[float, dict | None]:
    brackets = service.weight_brackets or []
    if weight_kg is None or not brackets:
        return 1.0, None
    chosen = None
    for br in brackets:
        try:
            lo = float(br.get("min", 0))
            hi = float(br.get("max", float("inf")))
        except (TypeError, ValueError):
            continue
        if lo <= weight_kg <= hi:
            chosen = br
            break
    if chosen is None:
        # Above all defined brackets -> use the heaviest one.
        try:
            chosen = max(brackets, key=lambda b: float(b.get("max", 0)))
        except (TypeError, ValueError):
            return 1.0, None
    try:
        return float(chosen.get("mult", 1.0)), chosen
    except (TypeError, ValueError):
        return 1.0, chosen


def quote(service: Service, breed: str | None = None, weight_kg: float | None = None) -> dict[str, Any]:
    """Compute a price breakdown for a service given optional breed/weight."""
    breed_mult, breed_matched = _breed_multiplier(service, breed)
    weight_mult, weight_bracket = _weight_multiplier(service, weight_kg)
    total = round(service.base_price * breed_mult * weight_mult, 2)

    notes: list[str] = []
    if breed and breed_matched is None and service.breed_modifier:
        notes.append(
            f"No specific breed surcharge on file for '{breed}'; using the standard rate."
        )
    if weight_kg is None and service.weight_brackets:
        notes.append("Price can vary by weight; share your pet's weight for an exact quote.")

    line_items = [{"label": f"{service.title} (base)", "amount": round(service.base_price, 2)}]
    if breed_mult != 1.0:
        line_items.append({"label": f"Breed adjustment ({breed_matched}) x{breed_mult}", "amount": None})
    if weight_mult != 1.0 and weight_bracket is not None:
        rng = f"{weight_bracket.get('min')}-{weight_bracket.get('max')}kg"
        line_items.append({"label": f"Weight adjustment ({rng}) x{weight_mult}", "amount": None})

    return {
        "service_id": service.service_id,
        "title": service.title,
        "description": service.description,
        "base_price": round(service.base_price, 2),
        "duration_min": service.duration_min,
        "breed_multiplier": breed_mult,
        "breed_matched": breed_matched,
        "weight_multiplier": weight_mult,
        "weight_bracket": weight_bracket,
        "total": total,
        "line_items": line_items,
        "notes": notes,
    }


def closest_service(services: list[Service], hint: str | None) -> Service | None:
    """Best-effort service match for a free-text hint (Requirements Case 3).

    Falls back to the cheapest service so the flow always has *something* to
    suggest rather than dead-ending.
    """
    if not services:
        return None
    if hint:
        h = hint.strip().lower()
        # direct substring hit on title or description
        for svc in services:
            if h in svc.title.lower() or (svc.description and h in svc.description.lower()):
                return svc
        # fuzzy on titles
        titles = {svc.title.lower(): svc for svc in services}
        match = difflib.get_close_matches(h, list(titles), n=1, cutoff=0.4)
        if match:
            return titles[match[0]]
    return min(services, key=lambda s: s.base_price)
