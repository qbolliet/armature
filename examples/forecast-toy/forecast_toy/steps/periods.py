"""Periods of the series, written as in SDMX (``2024``, ``2024-Q1``, ``2024-03``).

The observations and the forecasts carry their period as text, in the
notation of the statistical providers, so that downloaded and simulated
series share one layout. These helpers convert it to pandas periods (sorting,
arithmetic) and to the instant recorded by the freshness registry.
"""
# Importation des modules
# Modules de base
from __future__ import annotations

from datetime import datetime

import pandas as pd

# Fréquences prises en charge : code SDMX → fréquence pandas
FREQUENCIES = {"A": "Y", "Q": "Q", "M": "M"}


# Conversion d'une période texte en période pandas
def to_period(text: str, frequency: str) -> pd.Period:
    """Parse a period written in SDMX notation.

    Args:
        text: Period (``2024``, ``2024-Q1`` or ``2024-03``).
        frequency: SDMX frequency code (``A``, ``Q`` or ``M``).

    Returns:
        The pandas period.

    Raises:
        KeyError: If the frequency is not supported.

    Examples:
        >>> to_period("2024-Q2", "Q").quarter
        2
    """
    return pd.Period(str(text).replace("-Q", "Q"), freq=FREQUENCIES[frequency])


# Écriture d'une période pandas en notation SDMX
def format_period(period: pd.Period, frequency: str) -> str:
    """Write a pandas period in SDMX notation.

    Args:
        period: Pandas period.
        frequency: SDMX frequency code (``A``, ``Q`` or ``M``).

    Returns:
        The period as text.

    Examples:
        >>> format_period(to_period("2024-Q4", "Q") + 1, "Q")
        '2025-Q1'
        >>> format_period(to_period("2024-12", "M") + 1, "M")
        '2025-01'
    """
    if frequency == "Q":
        return f"{period.year}-Q{period.quarter}"
    if frequency == "M":
        return f"{period.year}-{period.month:02d}"
    return str(period.year)


# Instant de début d'une période, en UTC
def period_start(text: str, frequency: str) -> datetime:
    """Return the start of a period as an aware UTC instant.

    The freshness registry compares this instant with the one it recorded: a
    series whose last observed period moved forward is refitted.

    Args:
        text: Period in SDMX notation.
        frequency: SDMX frequency code.

    Returns:
        The start of the period, in UTC.

    Examples:
        >>> period_start("2024-Q2", "Q").isoformat()
        '2024-04-01T00:00:00+00:00'
    """
    return to_period(text, frequency).start_time.tz_localize("UTC").to_pydatetime()
