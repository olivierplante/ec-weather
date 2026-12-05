"""Tests for the ECWeather entity — ensures merge parameters are passed correctly.

These tests exist specifically to prevent regressions where new parameters
added to merge/transform functions are not propagated through the weather entity.
"""

from __future__ import annotations

import inspect
from datetime import datetime
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from freezegun import freeze_time
from homeassistant.util import dt as dt_util

from ec_weather.transforms import merge_weong_into_daily, build_unified_hourly
from ec_weather.weather import ECWeather


@pytest.fixture
def toronto_timezone():
    """Use a local timezone with DST and restore it after each test."""
    with patch.object(dt_util, "DEFAULT_TIME_ZONE", ZoneInfo("America/Toronto")):
        yield


def _weather_entity(daily, periods=None, language="en"):
    """Build an entity with coordinator data, without network requests."""
    weather = MagicMock()
    weather.data = {"daily": daily, "hourly": []}
    weong = MagicMock()
    weong.data = {"periods": periods} if periods else None
    return ECWeather(weather, weong, "on-118", "Ottawa", language)


@pytest.mark.usefixtures("toronto_timezone")
class TestDailyForecastDates:
    """Daily forecasts must be parseable without shifting the local calendar day."""

    @pytest.mark.parametrize("merged", [False, True])
    @pytest.mark.parametrize(
        ("language", "period"),
        [("en", "Today"), ("en", "Saturday"), ("fr", "Samedi")],
    )
    @freeze_time("2026-12-04T12:00:00Z")
    async def test_uses_date_instead_of_localized_label(self, merged, language, period):
        """Both EC-only and real WEonG merges emit a UTC timestamp."""
        daily = [{
            "date": "2026-12-05", "period": period,
            "temp_high": 11, "temp_low": 2, "icon_code": 1, "precip_prob": 23,
        }]
        periods = {("2026-12-05", "day"): {
            "pop": 23, "rain_mm": None, "snow_cm": None, "timesteps": [],
        }} if merged else None
        entity = _weather_entity(daily, periods, language)

        forecast = await entity.async_forecast_daily()

        assert len(forecast) == 1
        assert forecast[0]["datetime"] == "2026-12-05T05:00:00+00:00"
        assert forecast[0]["temperature"] == 11
        assert forecast[0]["templow"] == 2
        assert forecast[0]["precipitation_probability"] == 25
        assert daily[0]["period"] == period

    @pytest.mark.parametrize(
        ("date", "utc_hour"),
        [("2026-03-08", 5), ("2026-03-09", 4), ("2026-07-01", 4),
         ("2026-11-01", 4), ("2026-11-02", 5)],
    )
    async def test_preserves_forecast_day_across_dst(self, date, utc_hour):
        """Use the forecast date's offset, not today's date or UTC midnight."""
        entity = _weather_entity([{"date": date, "period": "Today"}])

        forecast = await entity.async_forecast_daily()

        timestamp = datetime.fromisoformat(forecast[0]["datetime"])
        assert timestamp.hour == utc_hour
        assert timestamp.utcoffset().total_seconds() == 0
        local = timestamp.astimezone(ZoneInfo("America/Toronto"))
        assert local.date().isoformat() == date
        assert local.hour == 0

    @pytest.mark.parametrize("invalid", [None, "", "Tonight", "2026-02-30", 123, {}])
    async def test_skips_invalid_dates_without_losing_valid_rows(self, invalid):
        """One missing or malformed date must not break the whole forecast."""
        entity = _weather_entity([
            {"date": invalid, "period": "Tonight"},
            {"date": "2026-12-05", "period": "Saturday"},
            {"period": "Sunday"},
        ])

        forecast = await entity.async_forecast_daily()

        assert len(forecast) == 1
        assert forecast[0]["datetime"] == "2026-12-05T05:00:00+00:00"

    async def test_keeps_leading_tonight_forecast(self):
        """A night-only first row has a date even though its high is absent."""
        entity = _weather_entity([
            {"date": "2026-12-04", "period": "Tonight", "temp_low": 9},
            {"date": "2026-12-05", "period": "Saturday", "temp_high": 11},
        ])

        forecast = await entity.async_forecast_daily()

        assert [item["datetime"] for item in forecast] == [
            "2026-12-04T05:00:00+00:00", "2026-12-05T05:00:00+00:00",
        ]
        assert forecast[0]["temperature"] is None
        assert forecast[0]["templow"] == 9

    async def test_empty_forecast(self):
        """An empty response remains an empty forecast."""
        assert await _weather_entity([]).async_forecast_daily() == []


class TestMergeWeongSignatureSync:
    """Verify that the weather entity passes all required parameters to merge functions.

    When new parameters are added to merge_weong_into_daily or build_unified_hourly,
    the weather entity must pass them. These tests catch missing parameter regressions.
    """

    def test_merge_weong_into_daily_has_lang_param(self) -> None:
        """merge_weong_into_daily must accept a lang parameter."""
        sig = inspect.signature(merge_weong_into_daily)
        assert "lang" in sig.parameters, (
            "merge_weong_into_daily is missing 'lang' parameter — "
            "was it removed or renamed?"
        )

    def test_merge_weong_into_daily_has_hourly_forecast_param(self) -> None:
        """merge_weong_into_daily must accept hourly_forecast for timestep enrichment."""
        sig = inspect.signature(merge_weong_into_daily)
        assert "hourly_forecast" in sig.parameters, (
            "merge_weong_into_daily is missing 'hourly_forecast' parameter"
        )

    def test_build_unified_hourly_has_lang_param(self) -> None:
        """build_unified_hourly must accept a lang parameter."""
        sig = inspect.signature(build_unified_hourly)
        assert "lang" in sig.parameters, (
            "build_unified_hourly is missing 'lang' parameter"
        )

    def test_weather_entity_stores_language(self) -> None:
        """ECWeather must accept and store a language parameter."""
        sig = inspect.signature(ECWeather.__init__)
        assert "language" in sig.parameters, (
            "ECWeather.__init__ is missing 'language' parameter — "
            "it must pass lang to merge_weong_into_daily"
        )


class TestWeatherEntityForecastMerge:
    """Test that async_forecast_daily passes hourly data and lang to the merge function."""

    def test_async_forecast_daily_calls_merge_with_hourly(self) -> None:
        """async_forecast_daily must pass hourly forecast data to merge_weong_into_daily.

        Without this, timestep enrichment doesn't happen and daily popups
        show empty timelines with missing icons and temperatures.
        """
        source = inspect.getsource(ECWeather.async_forecast_daily)
        # The merge runs through build_daily_view (the lockstep merge+trim
        # wrapper) and must include hourly data (3rd positional arg).
        assert "hourly" in source and "build_daily_view" in source, (
            "async_forecast_daily must pass hourly data to build_daily_view — "
            "without it, daily popup timesteps won't be enriched with EC hourly data"
        )

    def test_async_forecast_daily_calls_merge_with_lang(self) -> None:
        """async_forecast_daily must pass lang to merge_weong_into_daily."""
        source = inspect.getsource(ECWeather.async_forecast_daily)
        assert "lang=" in source or "self._language" in source, (
            "async_forecast_daily must pass language to merge_weong_into_daily"
        )
