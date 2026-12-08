from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import timedelta

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    AuthError,
    RateLimitError,
    SputnikApiClient,
    SputnikCamera,
    SputnikProfile,
)
from .const import (
    CAMERA_REFRESH_COOLDOWN_SECONDS,
    DOMAIN,
    SCAN_INTERVAL_SECONDS,
    _LOGGER,
)


@dataclass
class SputnikData:
    profile: SputnikProfile
    cameras: list[SputnikCamera] = field(default_factory=list)


class SputnikCoordinator(DataUpdateCoordinator[SputnikData]):
    def __init__(
        self, hass: HomeAssistant, client: SputnikApiClient, entry: ConfigEntry
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=SCAN_INTERVAL_SECONDS),
        )
        self.client = client
        self.entry = entry
        self.last_refresh_monotonic: float = 0.0
        self._refresh_lock = asyncio.Lock()
        self._reauth_lock = asyncio.Lock()
        self._rate_limit_until: float = 0.0

    async def async_handle_auth_error(self) -> None:
        async with self._reauth_lock:
            flows = self.hass.config_entries.flow.async_progress_by_handler(DOMAIN)
            if any(
                f["context"].get("source") == SOURCE_REAUTH
                and f["context"].get("entry_id") == self.entry.entry_id
                for f in flows
            ):
                return
            self.entry.async_start_reauth(self.hass)

    async def _fetch_data(self) -> SputnikData:
        profile = await self.client.async_get_profile()
        cameras = await self.client.async_get_all_cameras(profile)
        self.last_refresh_monotonic = time.monotonic()
        return SputnikData(profile=profile, cameras=cameras)

    async def _async_update_data(self) -> SputnikData:
        try:
            return await self._fetch_data()
        except AuthError as err:
            raise ConfigEntryAuthFailed("Sputnik authentication expired") from err
        except RateLimitError as err:
            self._rate_limit_until = time.monotonic() + (err.retry_after or 60.0)
            raise UpdateFailed("Sputnik API rate limited") from err
        except Exception as err:
            raise UpdateFailed(f"Sputnik API update failed: {type(err).__name__}") from err

    async def async_refresh_cameras(self, force: bool = False) -> SputnikData | None:
        async with self._refresh_lock:
            now = time.monotonic()
            if now < self._rate_limit_until:
                return self.data
            if not force and (now - self.last_refresh_monotonic) < CAMERA_REFRESH_COOLDOWN_SECONDS:
                return self.data
            try:
                data = await self._fetch_data()
            except AuthError:
                await self.async_handle_auth_error()
                return None
            except RateLimitError as err:
                self._rate_limit_until = time.monotonic() + (err.retry_after or 60.0)
                return self.data
            except Exception:  # noqa: BLE001
                return self.data
            self.async_set_updated_data(data)
            return data

    async def async_fetch_fresh_cameras(self) -> list[SputnikCamera]:
        try:
            data = await self._fetch_data()
        except AuthError:
            await self.async_handle_auth_error()
            raise
        self.async_set_updated_data(data)
        return data.cameras
