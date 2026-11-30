"""Data classes, input validation, time helpers, and GuestProfile."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

SEVERITY_MILD = "mild"
SEVERITY_SEVERE = "severe"
SEVERITY_ANAPHYLAXIS = "anaphylaxis"

DECISION_SAFE = "SAFE"
DECISION_CAUTION = "CAUTION"
DECISION_BLOCKED = "BLOCKED"

SOURCE_DIRECT = "direct_contains"
SOURCE_HIDDEN_TWO_HOP = "hidden_two_hop"
SOURCE_TRACE = "may_contain_trace"

ISTANBUL_TZ = ZoneInfo("Europe/Istanbul")


def clean_text(value, field_name):
    """Strip extra spaces and reject empty text."""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text.")
    cleaned = " ".join(value.strip().split())
    if cleaned == "":
        raise ValueError(f"{field_name} cannot be empty.")
    return cleaned


def clean_optional_text(value):
    """Trim optional text and allow an empty string."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("Optional text must be a string.")
    return " ".join(value.strip().split())


def validate_positive_id(value, field_name):
    """Check that an ID is a positive integer (and not a bool)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be a positive whole number.")
    if value <= 0:
        raise ValueError(f"{field_name} must be greater than zero.")
    return value


def validate_severity(severity):
    """Normalize and check allergy severity."""
    text = clean_text(severity, "severity").lower()
    if text == SEVERITY_MILD or text == SEVERITY_SEVERE or text == SEVERITY_ANAPHYLAXIS:
        return text
    raise ValueError("Severity must be 'mild', 'severe', or 'anaphylaxis'.")


def validate_iso_date(date_text):
    """Check that a date string uses YYYY-MM-DD format."""
    text = clean_text(date_text, "date")
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        raise ValueError("Please enter a valid date in YYYY-MM-DD format.")
    try:
        parsed = date.fromisoformat(text)
    except ValueError:
        raise ValueError("Please enter a valid date in YYYY-MM-DD format.")
    return parsed.isoformat()


def now_utc_iso():
    """Return the current UTC timestamp in ISO format."""
    return datetime.now(UTC).isoformat()


def format_istanbul_time(iso_text):
    """Convert a stored UTC timestamp to Europe/Istanbul time for display."""
    parsed = datetime.fromisoformat(iso_text)
    local_time = parsed.astimezone(ISTANBUL_TZ)
    return local_time.strftime("%d %b %Y %H:%M %z")


@dataclass
class Allergen:
    id: int
    slug: str
    name: str
    category: str


@dataclass
class FoodItem:
    id: int
    external_id: str
    source: str
    name: str
    brand: str
    category: str
    ingredients_text: str


@dataclass
class FoodAllergenTag:
    allergen_id: int
    slug: str
    name: str
    relation_type: str


@dataclass
class IngredientLink:
    food_id: int
    food_name: str
    ingredient_id: int
    ingredient_name: str
    allergen_id: int
    allergen_slug: str
    allergen_name: str


@dataclass
class Guest:
    id: int
    full_name: str
    room_or_group: str
    created_at: str


@dataclass
class GuestAllergy:
    guest_id: int
    allergen_id: int
    allergen_slug: str
    allergen_name: str
    severity: str
    note: str


@dataclass
class SafetyCheckRecord:
    id: int
    guest_id: int
    guest_name: str
    food_item_id: int
    food_name: str
    decision: str
    reason: str
    checked_at: str


@dataclass
class AlertLogRecord:
    id: int
    check_id: int
    channel: str
    status: str
    response_text: str
    sent_at: str


@dataclass
class AllergenFinding:
    allergen_slug: str
    allergen_name: str
    severity: str
    source_type: str
    detail: str


@dataclass
class SafetyDecision:
    guest: Guest
    food: FoodItem
    decision: str
    findings: list
    safe_alternatives: list
    reason: str
    next_step: str


class GuestProfile:
    """Holds a guest and validates changes to their allergy list."""

    def __init__(self, guest):
        if not isinstance(guest, Guest):
            raise ValueError("guest must be a Guest record.")
        self._guest = guest
        self._allergies = []

    @property
    def guest(self):
        return self._guest

    @property
    def allergies(self):
        return list(self._allergies)

    def add_allergy(self, allergy):
        """Add one allergy record if it is valid and not duplicated."""
        if not isinstance(allergy, GuestAllergy):
            raise ValueError("allergy must be a GuestAllergy record.")
        validate_severity(allergy.severity)
        existing = self.get_allergy(allergy.allergen_slug)
        if existing is not None:
            raise ValueError(
                f"Guest already has an allergy entry for '{allergy.allergen_slug}'."
            )
        self._allergies.append(allergy)

    def get_allergy(self, allergen_slug):
        target = allergen_slug.strip().lower()
        for item in self._allergies:
            if item.allergen_slug == target:
                return item
        return None

    def has_allergies(self):
        return len(self._allergies) > 0
