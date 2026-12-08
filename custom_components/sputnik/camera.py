from __future__ import annotations

import time

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import SputnikConfigEntry
from .api import SputnikCamera
from .const import (
    CAMERA_STREAM_STALE_SECONDS,
    CONF_DEVICE_TITLES,
    CONF_SELECTED_CAMERAS,
    DOMAIN,
    SUGGESTED_OBJECT_IDS,
)
from .coordinator import SputnikCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SputnikConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    selected: list[str] | None = entry.options.get(CONF_SELECTED_CAMERAS)
    titles: dict[str, str] = entry.options.get(CONF_DEVICE_TITLES, {})
    by_key = {cam.key: cam for cam in coordinator.data.cameras}

    entities: list[SputnikCameraEntity] = []
    if selected is not None:
        for key in selected:
            if key in by_key:
                cam = by_key[key]
            elif ":" in key:
                address_id, uuid = key.split(":", 1)
                cam = SputnikCamera(
                    uuid=uuid,
                    device_uuid="",
                    address_id=address_id,
                    title=titles.get(key, uuid),
                )
            else:
                continue
            entities.append(SputnikCameraEntity(coordinator, cam))
    else:
        for cam in coordinator.data.cameras:
            if (cam.stream_url or cam.preview) and not cam.requires_premium_access:
                entities.append(SputnikCameraEntity(coordinator, cam))

    async_add_entities(entities)


class SputnikCameraEntity(CoordinatorEntity[SputnikCoordinator], Camera):
    _attr_has_entity_name = False

    def __init__(self, coordinator: SputnikCoordinator, cam: SputnikCamera) -> None:
        CoordinatorEntity.__init__(self, coordinator)
        Camera.__init__(self)
        self._address_id = cam.address_id
        self._uuid = cam.uuid
        title = cam.title or "Camera"
        self._attr_name = title
        self._attr_unique_id = f"{DOMAIN}_{cam.address_id}_{cam.uuid}_camera"
        self._suggested_object_id = SUGGESTED_OBJECT_IDS.get(title)
        self._attr_supported_features = CameraEntityFeature.STREAM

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

    @property
    def is_recording(self) -> bool:
        return False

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
        return super().available and cam is not None and not cam.requires_premium_access

    @callback
    def _handle_coordinator_update(self) -> None:
        cam = self._find_camera()
        if (cam is None or cam.requires_premium_access) and self.stream is not None:
            self.hass.async_create_task(self._stop_active_stream())
        super()._handle_coordinator_update()

    async def _stop_active_stream(self) -> None:
        if self.stream is not None:
            try:
                await self.stream.stop()
            except Exception:  # noqa: BLE001
                pass

    async def stream_source(self) -> str | None:
        elapsed = time.monotonic() - self.coordinator.last_refresh_monotonic
        if elapsed >= CAMERA_STREAM_STALE_SECONDS:
            await self.coordinator.async_refresh_cameras(force=False)
        cam = self._find_camera()
        if cam is None or cam.requires_premium_access:
            await self._stop_active_stream()
            return None
        return cam.stream_url or None

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        cam = self._find_camera()
        if cam is None or cam.requires_premium_access or not cam.preview:
            return None
        data, status = await self.coordinator.client.async_fetch_bytes(cam.preview)
        if data is None and status in (401, 403, 404, 410):
            await self.coordinator.async_refresh_cameras(force=True)
            cam = self._find_camera()
            if cam is not None and not cam.requires_premium_access and cam.preview:
                data, _status = await self.coordinator.client.async_fetch_bytes(cam.preview)
        return data
