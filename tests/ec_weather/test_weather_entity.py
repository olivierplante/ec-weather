"""Tests for the ECWeather entity — ensures merge parameters are passed correctly.

These tests exist specifically to prevent regressions where new parameters
added to merge/transform functions are not propagated through the weather entity.
"""

from __future__ import annotations

import inspect
from datetime import date
from unittest.mock import MagicMock

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from ec_weather.transforms import merge_weong_into_daily, build_unified_hourly
from ec_weather.weather import ECWeather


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


def _coordinators(daily):
    weather = MagicMock()
    weather.last_update_success = True
    weather.data = {"daily": daily, "hourly": [], "updated": "2026-12-13T03:00:00Z"}
    weong = MagicMock()
    weong.data = None
    return weather, weong


class TestDailyForecastDatetime:
    """The daily forecast's datetime must be an ISO timestamp, not EC's period name.

    EC names its periods "Tonight", "Sunday", ... HA's daily forecast card and
    weather.get_forecasts consumers parse `datetime` as a timestamp, so a period
    name renders as an invalid date.
    """

    async def test_datetime_is_start_of_local_day_for_item_date(
        self, hass: HomeAssistant
    ) -> None:
        daily = [
            {"period": "Tonight", "date": "2026-12-12",
             "temp_low": -11, "icon_code_night": 31},
            {"period": "Sunday", "date": "2026-12-13",
             "temp_high": 1, "temp_low": -7, "icon_code": 2},
        ]
        entity = ECWeather(*_coordinators(daily), "ab-52", "Test", "en")

        forecast = await entity.async_forecast_daily()

        assert [f["datetime"] for f in forecast] == [
            dt_util.start_of_local_day(date(2026, 12, 12)).isoformat(),
            dt_util.start_of_local_day(date(2026, 12, 13)).isoformat(),
        ]
        for f in forecast:
            assert dt_util.parse_datetime(f["datetime"]) is not None

    async def test_row_without_date_is_skipped(self, hass: HomeAssistant) -> None:
        daily = [
            {"period": "Sunday", "temp_high": 1, "temp_low": -7, "icon_code": 2},
            {"period": "Monday", "date": "2026-12-14",
             "temp_high": 6, "temp_low": -1, "icon_code": 0},
        ]
        entity = ECWeather(*_coordinators(daily), "ab-52", "Test", "en")

        forecast = await entity.async_forecast_daily()

        assert len(forecast) == 1
        assert forecast[0]["datetime"] == (
            dt_util.start_of_local_day(date(2026, 12, 14)).isoformat()
        )
