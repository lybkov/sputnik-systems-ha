from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ApiError, AuthError, SputnikApiClient
from .const import (
    CONF_APP_NAME,
    CONF_APP_VERSION,
    CONF_BASE_URL,
    CONF_JWT,
    CONF_PHONE,
    DEFAULT_APP_NAME,
    DEFAULT_APP_VERSION,
    DEFAULT_BASE_URL,
)
from .coordinator import SputnikCoordinator

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.CAMERA]

type SputnikConfigEntry = ConfigEntry[SputnikCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: SputnikConfigEntry) -> bool:
    data = entry.data
    session = async_get_clientsession(hass)
    client = SputnikApiClient(
        base_url=data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
        jwt=data.get(CONF_JWT, ""),
        app_version=data.get(CONF_APP_VERSION, DEFAULT_APP_VERSION),
        app_name=data.get(CONF_APP_NAME, DEFAULT_APP_NAME),
        phone=data.get(CONF_PHONE, ""),
        session=session,
    )

    coordinator = SputnikCoordinator(hass, client, entry)
    try:
        await coordinator.async_config_entry_first_refresh()
    except ConfigEntryAuthFailed:
        raise
    except AuthError as err:
        raise ConfigEntryAuthFailed("Invalid credentials") from err
    except ApiError as err:
        raise ConfigEntryNotReady(f"Cannot connect to Sputnik API: {err}") from err

    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_update_listener(hass: HomeAssistant, entry: SputnikConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: SputnikConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
