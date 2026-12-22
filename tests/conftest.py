"""Fixtures: custom integrations on; synthetic Oura nights."""
from __future__ import annotations

import datetime as dt
import random
from unittest.mock import AsyncMock, patch

import pytest

from homeassistant.components.application_credentials import ClientCredential, async_import_client_credential
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.sleep_climate.const import DOMAIN


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
async def setup_credentials(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "application_credentials", {})
    await async_import_client_credential(hass, DOMAIN, ClientCredential("client-id", "client-secret"), DOMAIN)


@pytest.fixture(autouse=True)
def no_pubmed(request):
    """The study library isn't refreshed from PubMed in tests (test_studies.py mocks PubMed itself)."""
    if "pubmed" in request.keywords:
        with patch("custom_components.sleep_climate.studies.PAUSE_S", 0):
            yield
        return
    with patch("custom_components.sleep_climate.studies.StudyLibrary.async_refresh", AsyncMock()):
        yield


def oura_night(day: dt.date, *, bed: str = "22:30", hours: float = 8.0, latency_min: int = 12, deep_min: int = 90,
               late_awake_epochs: int = 0, tz: str = "-08:00", seed: int = 0, breath: float | None = 14.5,
               lowest_hr: int = 48) -> dict:
    """A plausible Oura `sleep` document for the night ending on `day`."""
    rnd = random.Random(seed or day.toordinal())
    h, m = (int(x) for x in bed.split(":"))
    start = dt.datetime.combine(day - dt.timedelta(days=1), dt.time(h, m))
    epochs = int(hours * 12)
    lat = max(1, latency_min // 5)
    ph = ["4"] * lat
    deep_left = deep_min // 5
    for i in range(epochs - lat):
        cycle = (i % 18)
        if i < 48 and cycle < 6 and deep_left > 0:
            ph.append("1")
            deep_left -= 1
        elif cycle >= 14 and i > 24:
            ph.append("3")
        else:
            ph.append("2")
    for k in range(late_awake_epochs):  # awake in the second half
        ph[min(len(ph) - 1, 60 + 2 * k)] = "4"
    ph = "".join(ph)
    end = start + dt.timedelta(minutes=5 * len(ph))
    iso = lambda t: t.strftime("%Y-%m-%dT%H:%M:%S") + tz  # noqa: E731
    return {
        "id": f"s-{day.isoformat()}", "day": day.isoformat(), "type": "long_sleep",
        "bedtime_start": iso(start), "bedtime_end": iso(end),
        "latency": latency_min * 60, "deep_sleep_duration": ph.count("1") * 300, "rem_sleep_duration": ph.count("3") * 300,
        "awake_time": ph.count("4") * 300, "total_sleep_duration": sum(ph.count(c) for c in "123") * 300,
        "efficiency": 90, "average_heart_rate": 55 + rnd.random(), "lowest_heart_rate": lowest_hr, "average_hrv": 45,
        "average_breath": breath, "sleep_phase_5_min": ph,
    }


def oura_history(today: dt.date, n: int = 70, **last) -> list[dict]:
    """n ordinary nights up to yesterday, then last night with `last`'s changes."""
    out = [oura_night(today - dt.timedelta(days=k), latency_min=10 + k % 5, deep_min=85 + (k * 7) % 20, seed=k)
           for k in range(n, 0, -1)]
    out.append(oura_night(today, **last))
    return out
