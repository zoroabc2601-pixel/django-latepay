"""Settings access for django-latepay.

All settings are optional and read lazily so ``override_settings`` in
tests (and per-environment configuration) behaves as Django users
expect:

``LATEPAY_DEFAULT_JURISDICTION``
    Rule pack used when an invoice does not name one: ``"uk"``,
    ``"eu"`` or ``"de"``. Default ``"uk"``.
``LATEPAY_CALENDAR``
    Business-day calendar used when deriving a due date from payment
    terms: ``"TARGET2"``, ``"UK"`` or ``"US"``. Default ``"UK"``.
``LATEPAY_ROLL``
    Roll convention applied to a derived due date: ``"none"``,
    ``"following"``, ``"preceding"`` or ``"modified-following"``.
    Default ``"none"`` — a statutory due date is a legal fact, so the
    default never silently moves it; opt in explicitly if your
    contracts roll to business days.
``LATEPAY_INCLUDE_FIXED_COMPENSATION``
    Whether statutory fixed compensation crystallizes when interest
    starts to run. Default ``True``.
"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

JURISDICTIONS = ("uk", "eu", "de")
CALENDARS = ("TARGET2", "UK", "US")
ROLLS = ("none", "following", "preceding", "modified-following")


def _choice(setting, default, choices, normalize):
    raw = getattr(settings, setting, default)
    value = normalize(str(raw).strip())
    if value not in choices:
        raise ImproperlyConfigured(
            f"{setting} must be one of {', '.join(choices)}, got {raw!r}"
        )
    return value


def default_jurisdiction() -> str:
    return _choice(
        "LATEPAY_DEFAULT_JURISDICTION", "uk", JURISDICTIONS, str.lower
    )


def calendar() -> str:
    return _choice("LATEPAY_CALENDAR", "UK", CALENDARS, str.upper)


def roll() -> str:
    return _choice("LATEPAY_ROLL", "none", ROLLS, str.lower)


def include_fixed_compensation() -> bool:
    return getattr(settings, "LATEPAY_INCLUDE_FIXED_COMPENSATION", True)
