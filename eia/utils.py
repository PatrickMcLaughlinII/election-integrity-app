"""Shared helpers: parsing, normalisation and validated CSV reading.

Design rule: functions here never touch the database and never print.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from datetime import date, datetime

#: Safety cap so a wrong file cannot exhaust memory on a beginner's PC.
MAX_CSV_ROWS = 500_000


class ValidationError(ValueError):
    """Raised when user-supplied input (a form field or CSV file) is invalid.

    The message is written for a non-programmer and is safe to show on screen.
    """


# --------------------------------------------------------------------------
# Dates and times
# --------------------------------------------------------------------------
def parse_dt(value: object) -> datetime | None:
    """Parse a local date-time such as '2026-11-03 20:15' or '2026-11-03T20:15:30'.

    Returns None when the text is empty, malformed, or carries a time-zone offset.
    (All times in this tool are *local wall-clock time* so that everything is
    comparable. Mixed time zones would silently produce wrong orderings.)
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return None
    return parsed


def parse_date(value: object) -> date | None:
    """Parse 'YYYY-MM-DD' or 'MM/DD/YYYY'. Returns None if empty or invalid."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def age_on(born: date, on: date) -> int:
    """Whole years of age on a given date."""
    return on.year - born.year - ((on.month, on.day) < (born.month, born.day))


def fmt_dt(value: datetime) -> str:
    """Canonical storage format for date-times: 'YYYY-MM-DDTHH:MM:SS'."""
    return value.replace(microsecond=0).isoformat()


# --------------------------------------------------------------------------
# Text normalisation
# --------------------------------------------------------------------------
_ADDRESS_WORDS = {
    "street": "st", "avenue": "ave", "road": "rd", "drive": "dr", "lane": "ln",
    "boulevard": "blvd", "court": "ct", "circle": "cir", "place": "pl",
    "apartment": "apt", "suite": "ste", "north": "n", "south": "s",
    "east": "e", "west": "w",
}


def normalize_name(value: str | None) -> str:
    """Lower-case, strip accents and punctuation, collapse spaces.

    >>> normalize_name("  Mary-Ann  O'Neil ")
    'mary ann o neil'
    """
    if not value:
        return ""
    text = unicodedata.normalize("NFKD", value)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9 ]+", " ", text.casefold())
    return " ".join(text.split())


def normalize_address(value: str | None) -> str:
    """Normalise an address so '12 Main Street' and '12 main st.' compare equal."""
    base = normalize_name(value)
    return " ".join(_ADDRESS_WORDS.get(tok, tok) for tok in base.split())


def require_text(value: object, label: str, max_len: int = 500) -> str:
    """Return stripped text, or raise ValidationError if blank / too long."""
    text = "" if value is None else str(value).strip()
    if not text:
        raise ValidationError(f"'{label}' is required.")
    if len(text) > max_len:
        raise ValidationError(f"'{label}' is too long (max {max_len} characters).")
    return text


def optional_text(value: object, label: str, max_len: int = 500) -> str:
    """Return stripped text (possibly empty); raise if too long."""
    text = "" if value is None else str(value).strip()
    if len(text) > max_len:
        raise ValidationError(f"'{label}' is too long (max {max_len} characters).")
    return text


def required_datetime(value: object, label: str) -> str:
    """Validate a required local date-time and return it in canonical form."""
    parsed = parse_dt(value)
    if parsed is None:
        raise ValidationError(
            f"'{label}' must be a local date and time like 2026-11-03 20:15 "
            "(no time-zone offset)."
        )
    return fmt_dt(parsed)


# --------------------------------------------------------------------------
# CSV reading
# --------------------------------------------------------------------------
def read_csv(raw: bytes | str, required: list[str], max_rows: int = MAX_CSV_ROWS) -> list[dict[str, str]]:
    """Read CSV content into a list of dicts with validated column names.

    * Header names are matched case-insensitively and trimmed.
    * Missing *columns* raise ValidationError (the file is the wrong shape).
    * Blank or malformed *cells* are kept as empty strings - the audit modules
      report those as flags instead of refusing the whole file.
    * Each row gets a '_row' key = its line number in the file (for reporting).
    """
    if isinstance(raw, bytes):
        try:
            text = raw.decode("utf-8-sig")  # tolerates the BOM that Excel adds
        except UnicodeDecodeError as exc:
            raise ValidationError(
                "The file is not UTF-8 text. In Excel use 'Save As > CSV UTF-8'."
            ) from exc
    else:
        text = raw.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValidationError("The file is empty or has no header row.")
    reader.fieldnames = [(name or "").strip().lower() for name in reader.fieldnames]
    missing = [col for col in required if col not in reader.fieldnames]
    if missing:
        raise ValidationError(
            "The file is missing required column(s): " + ", ".join(missing)
            + ". Found columns: " + ", ".join(f for f in reader.fieldnames if f)
        )
    rows: list[dict[str, str]] = []
    try:
        for row in reader:
            if len(rows) >= max_rows:
                raise ValidationError(f"The file has more than {max_rows:,} rows.")
            clean = {k: (v.strip() if isinstance(v, str) else "") for k, v in row.items() if k}
            clean["_row"] = str(reader.line_num)
            rows.append(clean)
    except csv.Error as exc:
        raise ValidationError(f"The file is not valid CSV: {exc}") from exc
    if not rows:
        raise ValidationError("The file has a header but no data rows.")
    return rows


def csv_safe(value: object) -> str:
    """Neutralise spreadsheet formula injection in exported CSV cells.

    A cell beginning with = + - @ (or tab/CR) can run as a formula when opened in
    Excel, so we prefix it with an apostrophe.
    """
    text = "" if value is None else str(value)
    if text and text[0] in "=+-@\t\r":
        return "'" + text
    return text
