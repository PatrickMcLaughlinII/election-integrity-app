"""Election Integrity Audit (EIA) - a review tool, not a verdict machine.

Every "flag" produced by this package is a *discrepancy that needs human review*.
A flag is NOT proof of fraud, error, or wrongdoing; many flags have innocent
explanations (typos, late paperwork, shared households, rescans for quality, ...).
"""

__version__ = "1.0.0"

DISCLAIMER = (
    "Flags are discrepancies for human review. They are not proof of fraud, "
    "misconduct, or error. Verify every flag against source records before "
    "drawing any conclusion."
)
