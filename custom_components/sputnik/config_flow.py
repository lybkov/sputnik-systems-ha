from __future__ import annotations

import time
from collections import Counter
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import (
    ApiError,
    AuthError,
    RateLimitError,
    SputnikApiClient,
    SputnikCamera,
    mask_phone,
    normalize_phone,
)
from .const import (
    CONF_APP_NAME,
    CONF_APP_VERSION,
    CONF_BASE_URL,
    CONF_DEVICE_TITLES,
    CONF_DOOR_MAP,
    CONF_JWT,
    CONF_PHONE,
    CONF_SELECTED_CAMERAS,
    CONF_SELECTED_DOORS,
    DEFAULT_APP_NAME,
    DEFAULT_APP_VERSION,
    DEFAULT_BASE_URL,
    DEFAULT_CAMERA_TITLES,
    DEFAULT_DOOR_TITLES,
    DOMAIN,
    SMS_COOLDOWN_SECONDS,
    _LOGGER,
)


def _error_base(err: Exception) -> str:
    if isinstance(err, AuthError):
        return "invalid_auth"
    if isinstance(err, RateLimitError):
        return "rate_limited"
    if isinstance(err, ApiError):
        return "cannot_connect"
    return "unknown"


def _label_with_disambiguation(cam: SputnikCamera, counts: Counter[str]) -> str:
    title = cam.title or cam.uuid
    if counts[title] > 1:
        return f"{title} ({cam.address_id})"
    return title


def _default_door_keys(door_candidates: list[SputnikCamera]) -> list[str]:
    counts = Counter(c.title for c in door_candidates)
    return [
        c.key
        for c in door_candidates
        if c.title in DEFAULT_DOOR_TITLES and counts[c.title] == 1
    ]


def _default_camera_keys(cam_candidates: list[SputnikCamera]) -> list[str]:
    counts = Counter(c.title for c in cam_candidates)
    return [
        c.key
        for c in cam_candidates
        if c.title in DEFAULT_CAMERA_TITLES and counts[c.title] == 1
    ]


def _device_selection_schema(
    cameras: list[SputnikCamera],
    default_doors: list[str] | None = None,
    default_cameras: list[str] | None = None,
    device_titles: dict[str, str] | None = None,
) -> vol.Schema:
    titles = device_titles or {}
    door_candidates = [c for c in cameras if c.device_uuid and c.can_open]
    cam_candidates = [
        c for c in cameras if (c.stream_url or c.preview) and not c.requires_premium_access
    ]

    door_counts = Counter(c.title or c.uuid for c in door_candidates)
    cam_counts = Counter(c.title or c.uuid for c in cam_candidates)

    door_options = [
        SelectOptionDict(value=c.key, label=_label_with_disambiguation(c, door_counts))
        for c in door_candidates
    ]
    cam_options = [
        SelectOptionDict(value=c.key, label=_label_with_disambiguation(c, cam_counts))
        for c in cam_candidates
    ]

    if default_doors is None:
        default_doors = _default_door_keys(door_candidates)
    else:
        present_doors = {c.key for c in door_candidates}
        for key in default_doors:
            if key not in present_doors:
                door_options.append(
                    SelectOptionDict(
                        value=key,
                        label=f"{titles.get(key, key)} (Недоступно)",
                    )
                )

    if default_cameras is None:
        default_cameras = _default_camera_keys(cam_candidates)
    else:
        present_cams = {c.key for c in cam_candidates}
        for key in default_cameras:
            if key not in present_cams:
                cam_options.append(
                    SelectOptionDict(
                        value=key,
                        label=f"{titles.get(key, key)} (Недоступно)",
                    )
                )

    return vol.Schema(
        {
            vol.Optional(CONF_SELECTED_DOORS, default=default_doors): SelectSelector(
                SelectSelectorConfig(
                    options=door_options,
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                )
            ),
            vol.Optional(CONF_SELECTED_CAMERAS, default=default_cameras): SelectSelector(
                SelectSelectorConfig(
                    options=cam_options,
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                )
            ),
        }
    )


def _titles_map(cameras: list[SputnikCamera], existing: dict[str, str] | None = None) -> dict[str, str]:
    merged = dict(existing or {})
    for cam in cameras:
        merged[cam.key] = cam.title or cam.uuid
    return merged


def _door_map(
    cameras: list[SputnikCamera], existing: dict[str, dict[str, str]] | None = None
) -> dict[str, dict[str, str]]:
    merged = dict(existing or {})
    for cam in cameras:
        if cam.device_uuid:
            merged[cam.key] = {
                "address_id": cam.address_id,
                "device_uuid": cam.device_uuid,
                "title": cam.title or cam.uuid,
            }
    return merged


class SputnikConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        super().__init__()
        self._phone: str = ""
        self._jwt: str = ""
        self._app_version: str = DEFAULT_APP_VERSION
        self._app_name: str = DEFAULT_APP_NAME
        self._base_url: str = DEFAULT_BASE_URL
        self._request_id: str = ""
        self._last_sms_sent: float = 0.0
        self._cooldown_until: float = 0.0
        self._cameras: list[SputnikCamera] = []

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return SputnikOptionsFlow(config_entry)

    def _in_cooldown(self) -> bool:
        now = time.monotonic()
        return now < self._cooldown_until or (now - self._last_sms_sent) < SMS_COOLDOWN_SECONDS

    async def _send_sms(self) -> str | None:
        if self._in_cooldown():
            return "rate_limited"
        client = self._build_client()
        try:
            self._request_id = await client.async_apply(self._phone)
            self._last_sms_sent = time.monotonic()
            return None
        except RateLimitError as err:
            if err.retry_after:
                self._cooldown_until = time.monotonic() + err.retry_after
            return "rate_limited"
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("SMS apply error: %s", type(err).__name__)
            return _error_base(err)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            normalized = normalize_phone(user_input.get(CONF_PHONE, ""))
            if not normalized:
                errors[CONF_PHONE] = "invalid_phone"
            else:
                self._phone = normalized
                err_key = await self._send_sms()
                if err_key:
                    errors["base"] = err_key
                else:
                    return await self.async_step_confirm()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_PHONE): str}),
            errors=errors,
        )

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("resend_code"):
                err_key = await self._send_sms()
                if err_key:
                    errors["base"] = err_key
            else:
                code = str(user_input.get("auth_code") or "").strip()
                if not code:
                    errors["auth_code"] = "invalid_code"
                else:
                    client = self._build_client()
                    try:
                        self._jwt = await client.async_confirm(self._request_id, code)
                        profile = await client.async_get_profile()
                        self._cameras = await client.async_get_all_cameras(profile)
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.debug("SMS confirm error: %s", type(err).__name__)
                        errors["base"] = _error_base(err)

                    if not errors:
                        await self.async_set_unique_id(self._phone)
                        self._abort_if_unique_id_configured()
                        return await self.async_step_devices()

        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(
                {
                    vol.Optional("auth_code", default=""): str,
                    vol.Optional("resend_code", default=False): bool,
                }
            ),
            errors=errors,
            description_placeholders={"phone": mask_phone(self._phone)},
        )

    async def async_step_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title=f"Sputnik ({mask_phone(self._phone)})",
                data={
                    CONF_PHONE: self._phone,
                    CONF_JWT: self._jwt,
                    CONF_APP_VERSION: self._app_version,
                    CONF_APP_NAME: self._app_name,
                    CONF_BASE_URL: self._base_url,
                },
                options={
                    CONF_SELECTED_DOORS: user_input.get(CONF_SELECTED_DOORS, []),
                    CONF_SELECTED_CAMERAS: user_input.get(CONF_SELECTED_CAMERAS, []),
                    CONF_DEVICE_TITLES: _titles_map(self._cameras),
                    CONF_DOOR_MAP: _door_map(self._cameras),
                },
            )

        return self.async_show_form(
            step_id="devices",
            data_schema=_device_selection_schema(self._cameras),
        )

    async def async_step_reauth(
        self, entry_data: dict[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        existing = self._get_reauth_entry()
        self._phone = existing.data[CONF_PHONE]
        self._app_version = existing.data.get(CONF_APP_VERSION, DEFAULT_APP_VERSION)
        self._app_name = existing.data.get(CONF_APP_NAME, DEFAULT_APP_NAME)
        self._base_url = existing.data.get(CONF_BASE_URL, DEFAULT_BASE_URL)

        if user_input is not None:
            err_key = await self._send_sms()
            if err_key:
                errors["base"] = err_key
            else:
                return await self.async_step_reauth_code()

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={"phone": mask_phone(self._phone)},
        )

    async def async_step_reauth_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("resend_code"):
                err_key = await self._send_sms()
                if err_key:
                    errors["base"] = err_key
            else:
                code = str(user_input.get("auth_code") or "").strip()
                if not code:
                    errors["auth_code"] = "invalid_code"
                else:
                    client = self._build_client()
                    try:
                        jwt = await client.async_confirm(self._request_id, code)
                        await client.async_get_profile()
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.debug("Reauth confirm error: %s", type(err).__name__)
                        errors["base"] = _error_base(err)

                    if not errors:
                        existing = self._get_reauth_entry()
                        return self.async_update_reload_and_abort(
                            existing,
                            data_updates={CONF_JWT: jwt},
                        )

        return self.async_show_form(
            step_id="reauth_code",
            data_schema=vol.Schema(
                {
                    vol.Optional("auth_code", default=""): str,
                    vol.Optional("resend_code", default=False): bool,
                }
            ),
            errors=errors,
            description_placeholders={"phone": mask_phone(self._phone)},
        )

    def _build_client(self) -> SputnikApiClient:
        return SputnikApiClient(
            base_url=self._base_url,
            app_version=self._app_version,
            app_name=self._app_name,
            phone=self._phone,
            session=async_get_clientsession(self.hass),
        )


class SputnikOptionsFlow(OptionsFlow):
    def __init__(self, config_entry: ConfigEntry) -> None:
        self._config_entry = config_entry
        self._cameras: list[SputnikCamera] = []

    def _remove_deselected_entities(
        self, removed_keys: set[str], domain: str, suffix: str
    ) -> None:
        if not removed_keys:
            return
        removed_uids = {
            f"{DOMAIN}_{key.replace(':', '_', 1)}_{suffix}" for key in removed_keys
        }
        ent_reg = er.async_get(self.hass)
        for reg_entry in er.async_entries_for_config_entry(
            ent_reg, self._config_entry.entry_id
        ):
            if reg_entry.domain == domain and reg_entry.unique_id in removed_uids:
                ent_reg.async_remove(reg_entry.entity_id)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            new_doors = list(user_input.get(CONF_SELECTED_DOORS, []))
            new_cameras = list(user_input.get(CONF_SELECTED_CAMERAS, []))
            old_doors = set(self._config_entry.options.get(CONF_SELECTED_DOORS, []))
            old_cameras = set(self._config_entry.options.get(CONF_SELECTED_CAMERAS, []))

            self._remove_deselected_entities(old_doors - set(new_doors), "button", "door")
            self._remove_deselected_entities(old_cameras - set(new_cameras), "camera", "camera")

            return self.async_create_entry(
                title="",
                data={
                    CONF_SELECTED_DOORS: new_doors,
                    CONF_SELECTED_CAMERAS: new_cameras,
                    CONF_DEVICE_TITLES: _titles_map(
                        self._cameras, self._config_entry.options.get(CONF_DEVICE_TITLES)
                    ),
                    CONF_DOOR_MAP: _door_map(
                        self._cameras, self._config_entry.options.get(CONF_DOOR_MAP)
                    ),
                },
            )

        coordinator = getattr(self._config_entry, "runtime_data", None)
        if (
            coordinator is not None
            and getattr(coordinator, "last_update_success", False)
            and getattr(coordinator, "data", None) is not None
        ):
            self._cameras = coordinator.data.cameras
        else:
            data = self._config_entry.data
            client = SputnikApiClient(
                base_url=data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
                jwt=data.get(CONF_JWT, ""),
                app_version=data.get(CONF_APP_VERSION, DEFAULT_APP_VERSION),
                app_name=data.get(CONF_APP_NAME, DEFAULT_APP_NAME),
                phone=data.get(CONF_PHONE, ""),
                session=async_get_clientsession(self.hass),
            )
            try:
                profile = await client.async_get_profile()
                self._cameras = await client.async_get_all_cameras(profile)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Options flow fetch error: %s", type(err).__name__)
                errors["base"] = _error_base(err)

        default_doors = self._config_entry.options.get(CONF_SELECTED_DOORS)
        default_cameras = self._config_entry.options.get(CONF_SELECTED_CAMERAS)
        device_titles = self._config_entry.options.get(CONF_DEVICE_TITLES, {})

        return self.async_show_form(
            step_id="init",
            data_schema=_device_selection_schema(
                self._cameras, default_doors, default_cameras, device_titles
            ),
            errors=errors,
        )
