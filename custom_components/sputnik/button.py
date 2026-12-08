from __future__ import annotations

import asyncio
import time

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import SputnikConfigEntry
from .api import AuthError, DoorPermissionError, RequestTimeoutError, SputnikCamera
from .const import (
    CONF_DEVICE_TITLES,
    CONF_DOOR_MAP,
    CONF_SELECTED_DOORS,
    DOMAIN,
    DOOR_PRESS_COOLDOWN_SECONDS,
    SUGGESTED_OBJECT_IDS,
)
from .coordinator import SputnikCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SputnikConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    selected: list[str] | None = entry.options.get(CONF_SELECTED_DOORS)
    titles: dict[str, str] = entry.options.get(CONF_DEVICE_TITLES, {})
    door_map: dict[str, dict[str, str]] = entry.options.get(CONF_DOOR_MAP, {})
    by_key = {cam.key: cam for cam in coordinator.data.cameras}

    entities: list[SputnikDoorButton] = []
    if selected is not None:
        for key in selected:
            expected_duid = door_map.get(key, {}).get("device_uuid", "")
            if key in by_key:
                cam = by_key[key]
                expected_duid = expected_duid or cam.device_uuid
            elif ":" in key:
                address_id, uuid = key.split(":", 1)
                cam = SputnikCamera(
                    uuid=uuid,
                    device_uuid=expected_duid,
                    address_id=address_id,
                    title=titles.get(key, uuid),
                )
            else:
                continue
            entities.append(SputnikDoorButton(coordinator, cam, expected_duid))
    else:
        for cam in coordinator.data.cameras:
            if cam.device_uuid and cam.can_open:
                entities.append(SputnikDoorButton(coordinator, cam, cam.device_uuid))

    async_add_entities(entities)


class SputnikDoorButton(CoordinatorEntity[SputnikCoordinator], ButtonEntity):
    _attr_should_poll = False
    _attr_icon = "mdi:door-open"
    _attr_has_entity_name = False

    def __init__(
        self,
        coordinator: SputnikCoordinator,
        cam: SputnikCamera,
        expected_device_uuid: str = "",
    ) -> None:
        super().__init__(coordinator)
        self._address_id = cam.address_id
        self._uuid = cam.uuid
        self._expected_device_uuid = expected_device_uuid
        self._lock = asyncio.Lock()
        self._last_press: float = 0.0
        title = cam.title or "Intercom"
        self._attr_name = title
        self._attr_unique_id = f"{DOMAIN}_{cam.address_id}_{cam.uuid}_door"
        self._suggested_object_id = SUGGESTED_OBJECT_IDS.get(title)

    @property
    def suggested_object_id(self) -> str | None:
        return self._suggested_object_id or super().suggested_object_id

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self._address_id}_{self._uuid}")},
            name=self._attr_name or "Intercom",
            manufacturer="Sputnik",
            model="Intercom",
        )

    def _find_camera(self) -> SputnikCamera | None:
        if not self.coordinator.last_update_success or self.coordinator.data is None:
            return None
        for cam in self.coordinator.data.cameras:
            if cam.uuid == self._uuid and cam.address_id == self._address_id:
                return cam
        return None

    @property
    def available(self) -> bool:
        cam = self._find_camera()
        return (
            super().available
            and cam is not None
            and cam.can_open
            and bool(cam.device_uuid)
        )

    async def async_press(self) -> None:
        if self.coordinator.entry.state != ConfigEntryState.LOADED:
            raise HomeAssistantError("Integration is not loaded")

        now = time.monotonic()
        if self._lock.locked() or (now - self._last_press) < DOOR_PRESS_COOLDOWN_SECONDS:
            raise HomeAssistantError("Door open request already in progress or too frequent")

        async with self._lock:
            now = time.monotonic()
            if (now - self._last_press) < DOOR_PRESS_COOLDOWN_SECONDS:
                raise HomeAssistantError("Door open request too frequent")
            self._last_press = now

            try:
                fresh_cameras = await self.coordinator.async_fetch_fresh_cameras()
            except AuthError as err:
                raise HomeAssistantError("Authentication expired") from err
            except Exception as err:  # noqa: BLE001
                raise HomeAssistantError(
                    f"Door device data unavailable: {type(err).__name__}"
                ) from err

            cam = next(
                (
                    c
                    for c in fresh_cameras
                    if c.uuid == self._uuid and c.address_id == self._address_id
                ),
                None,
            )
            if cam is None:
                raise HomeAssistantError("Door device is currently unavailable")
            if not cam.can_open or not cam.device_uuid or not cam.address_id:
                raise HomeAssistantError("Door opening is not permitted for this device")
            if self._expected_device_uuid and cam.device_uuid != self._expected_device_uuid:
                raise HomeAssistantError("Door device identifier mismatch")

            try:
                await self.coordinator.client.async_open_door(
                    cam.address_id, cam.device_uuid
                )
            except AuthError as err:
                await self.coordinator.async_handle_auth_error()
                raise HomeAssistantError("Authentication expired") from err
            except RequestTimeoutError as err:
                raise HomeAssistantError(
                    "Door open request timed out; operation result is unknown"
                ) from err
            except DoorPermissionError as err:
                raise HomeAssistantError(
                    "Door opening is forbidden by server (HTTP 403)"
                ) from err
            except Exception as err:  # noqa: BLE001
                raise HomeAssistantError(
                    f"Failed to open door: {type(err).__name__}"
                ) from err
