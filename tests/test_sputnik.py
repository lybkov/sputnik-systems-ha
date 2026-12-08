from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
from homeassistant import auth, config_entries, loader
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    area_registry,
    category_registry,
    device_registry,
    entity_registry,
    floor_registry,
    frame,
    issue_registry,
    label_registry,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from custom_components.sputnik.api import (  # noqa: E402
    ApiError,
    AuthError,
    DoorPermissionError,
    RateLimitError,
    RequestTimeoutError,
    SputnikAddress,
    SputnikApiClient,
    SputnikCamera,
    SputnikProfile,
    mask_phone,
    mask_token,
    normalize_phone,
)
from custom_components.sputnik.config_flow import _device_selection_schema  # noqa: E402
from custom_components.sputnik.const import (  # noqa: E402
    CONF_DEVICE_TITLES,
    CONF_DOOR_MAP,
    CONF_JWT,
    CONF_PHONE,
    CONF_SELECTED_CAMERAS,
    CONF_SELECTED_DOORS,
    DOMAIN,
    SIGN_SECRET,
)


def make_sample_cameras() -> list[SputnikCamera]:
    return [
        SputnikCamera(
            uuid="cam-gate",
            device_uuid="dev-gate",
            address_id="2976878",
            stream_url="https://stream.example/gate.ts",
            preview="https://img.example/gate.jpg",
            title="Калитка",
            can_open=True,
            requires_premium_access=False,
        ),
        SputnikCamera(
            uuid="cam-magnet",
            device_uuid="45a62d2e-4b27-454f-803f-d5c8e4d36c4b",
            address_id="2976878",
            stream_url="https://stream.example/magnet.ts",
            preview="https://img.example/magnet.jpg",
            title="Калитка Магнит",
            can_open=True,
            requires_premium_access=False,
        ),
        SputnikCamera(
            uuid="cam-ent2",
            device_uuid="dev-ent2",
            address_id="2976878",
            stream_url="https://stream.example/ent2.ts",
            preview="https://img.example/ent2.jpg",
            title="Подъезд 2",
            can_open=True,
            requires_premium_access=False,
        ),
        SputnikCamera(
            uuid="cam-plain",
            device_uuid="",
            address_id="2976878",
            stream_url="https://stream.example/cam.ts",
            preview="https://img.example/cam.jpg",
            title="Камера",
            can_open=False,
            requires_premium_access=False,
        ),
        SputnikCamera(
            uuid="cam-ent1-prem",
            device_uuid="dev-ent1",
            address_id="2976878",
            stream_url="https://stream.example/ent1.ts",
            preview="https://img.example/ent1.jpg",
            title="Подъезд 1",
            can_open=True,
            requires_premium_access=True,
        ),
        SputnikCamera(
            uuid="cam-ent3-prem",
            device_uuid="dev-ent3",
            address_id="2976878",
            stream_url="https://stream.example/ent3.ts",
            preview="https://img.example/ent3.jpg",
            title="Подъезд 3",
            can_open=False,
            requires_premium_access=True,
        ),
    ]


async def _init_hass(tmp_path: Path) -> HomeAssistant:
    (tmp_path / "configuration.yaml").write_text("", encoding="utf-8")
    (tmp_path / "custom_components").symlink_to(REPO_ROOT / "custom_components")
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    frame.async_setup(hass)
    await area_registry.async_load(hass)
    await floor_registry.async_load(hass)
    await label_registry.async_load(hass)
    await category_registry.async_load(hass)
    await device_registry.async_load(hass)
    await entity_registry.async_load(hass)
    await issue_registry.async_load(hass)
    hass.auth = await auth.auth_manager_from_config(
        hass, [{"type": "homeassistant"}], {}
    )
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await hass.config_entries.async_initialize()
    await hass.async_start()
    return hass


def test_hacs_and_json_files_and_no_hardcoded_personal_ids() -> None:
    hacs = json.loads((REPO_ROOT / "hacs.json").read_text(encoding="utf-8"))
    assert hacs["name"]
    assert hacs["homeassistant"] == "2026.2.0"
    manifest = json.loads(
        (REPO_ROOT / "custom_components/sputnik/manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["domain"] == "sputnik"
    assert manifest["config_flow"] is True
    for rel in [
        "custom_components/sputnik/strings.json",
        "custom_components/sputnik/translations/en.json",
        "custom_components/sputnik/translations/ru.json",
    ]:
        data = json.loads((REPO_ROOT / rel).read_text(encoding="utf-8"))
        assert "config" in data and "options" in data

    # F15: Personal IDs must not be hardcoded in distributed integration code
    for py_file in (REPO_ROOT / "custom_components/sputnik").glob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        assert "2976878" not in text
        assert "45a62d2e-4b27-454f-803f-d5c8e4d36c4b" not in text


def test_phone_normalization_and_masking() -> None:
    assert normalize_phone("+7 (999) 123-45-67") == "+79991234567"
    assert normalize_phone("89991234567") == "+79991234567"
    assert normalize_phone("79991234567") == "+79991234567"
    assert normalize_phone("9991234567") == "+79991234567"
    assert normalize_phone("12345") is None
    assert normalize_phone("+19991234567") is None
    assert mask_phone("+79991234567") == "+7***4567"
    assert mask_token("abcdef123456wxyz") == "abcdef...wxyz"


@pytest.mark.asyncio
async def test_single_auth_timestamp_and_xsign() -> None:
    captured: list[dict] = []

    class FakeResp:
        status = 200
        headers = {}
        reason = "OK"
        ok = True

        async def text(self) -> str:
            return '{"request_id": "req-1", "jwt": "jwt-1"}'

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    class FakeSession:
        closed = False

        def request(self, method, url, **kwargs):
            captured.append({"headers": kwargs["headers"], "json": kwargs["json"]})
            return FakeResp()

    client = SputnikApiClient(session=FakeSession())  # type: ignore[arg-type]
    with patch("custom_components.sputnik.api.time.time", side_effect=[1700000000.9, 1700000001.1]):
        await client.async_apply("+79991234567")
        await client.async_confirm("req-1", "1234")

    for call in captured:
        ts = call["json"]["time"]
        expected_sign = hmac.new(
            SIGN_SECRET.encode(), f"+79991234567-{ts}".encode(), hashlib.sha256
        ).hexdigest().lower()
        assert call["headers"]["X-Sign"] == expected_sign


@pytest.mark.asyncio
async def test_multi_address_devices_and_no_collisions() -> None:
    profile = SputnikProfile(
        addresses=[
            SputnikAddress(address_id="1001", title="Addr 1"),
            SputnikAddress(address_id="2002", title="Addr 2"),
        ],
        cameras=[
            SputnikCamera(uuid="same-uuid", device_uuid="d1", address_id="1001", title="Inline")
        ],
    )
    client = SputnikApiClient(jwt="secret-jwt")
    with patch.object(
        client,
        "async_get_cameras",
        side_effect=[
            [SputnikCamera(uuid="same-uuid", device_uuid="d1", address_id="1001", title="Gate 1", can_open=True)],
            [SputnikCamera(uuid="same-uuid", device_uuid="d2", address_id="2002", title="Gate 2", can_open=True)],
        ],
    ) as get_cams:
        cams = await client.async_get_all_cameras(profile)
        assert get_cams.call_count == 2
        assert len(cams) == 2
        assert cams[0].address_id == "1001" and cams[0].key == "1001:same-uuid"
        assert cams[1].address_id == "2002" and cams[1].key == "2002:same-uuid"


@pytest.mark.asyncio
async def test_api_error_handling_and_anonymized_logs(caplog: pytest.LogCaptureFixture) -> None:
    calls = 0

    class FakeResp:
        def __init__(self, status: int, body: str = "{}", headers: dict | None = None):
            self.status = status
            self._body = body
            self.headers = headers or {}
            self.reason = "ERR"
            self.ok = 200 <= status < 300

        async def text(self) -> str:
            return self._body

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    class FakeSession:
        closed = False

        def request(self, method, url, **kwargs):
            nonlocal calls
            calls += 1
            if "open_door" in url:
                raise TimeoutError("timed out")
            if "429" in url:
                return FakeResp(429, '{"code": 11005}', {"Retry-After": "45"})
            if "401" in url:
                return FakeResp(401, "{}")
            if "403" in url:
                return FakeResp(403, "{}")
            return FakeResp(500, '{"phone": "+79991234567", "jwt": "eyJsecret"}')

    client = SputnikApiClient(jwt="eyJsecretTokenValue", session=FakeSession())  # type: ignore[arg-type]

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(RequestTimeoutError):
            await client.async_open_door("2976878", "45a62d2e-4b27-454f-803f-d5c8e4d36c4b")
        assert calls == 1

        calls = 0
        with pytest.raises(ApiError) as err_500:
            await client.async_get_cameras("2976878")
        assert calls == 2
        assert "+79991234567" not in str(err_500.value)
        assert "2976878" not in str(err_500.value)

        with pytest.raises(RateLimitError) as exc_info:
            await client._request("GET", "429", operation="rate_test")
        assert exc_info.value.retry_after == 45.0

        with pytest.raises(AuthError):
            await client._request("GET", "401", operation="auth_test")

        with pytest.raises(DoorPermissionError):
            await client._request("POST", "403", operation="perm_test", forbidden_is_permission=True)

    # F20: No address_id, device_uuid, phone, or jwt in logs
    log_text = caplog.text
    assert "2976878" not in log_text
    assert "45a62d2e-4b27-454f-803f-d5c8e4d36c4b" not in log_text
    assert "+79991234567" not in log_text
    assert "eyJsecret" not in log_text


def test_default_selection_three_doors_four_cameras_and_ambiguous_titles() -> None:
    cams = make_sample_cameras()
    # Add an extra 5th non-premium camera to ensure F21 does NOT blindly pick all non-premium cameras
    cams.append(
        SputnikCamera(
            uuid="cam-extra",
            device_uuid="dev-extra",
            address_id="2976878",
            stream_url="https://stream.example/extra.ts",
            preview="https://img.example/extra.jpg",
            title="Двор",
            can_open=True,
            requires_premium_access=False,
        )
    )
    schema = _device_selection_schema(cams)
    defaults = schema({})
    assert sorted(defaults[CONF_SELECTED_DOORS]) == [
        "2976878:cam-ent2",
        "2976878:cam-gate",
        "2976878:cam-magnet",
    ]
    assert sorted(defaults[CONF_SELECTED_CAMERAS]) == [
        "2976878:cam-ent2",
        "2976878:cam-gate",
        "2976878:cam-magnet",
        "2976878:cam-plain",
    ]
    # Ambiguous title -> not auto-selected
    cams.append(
        SputnikCamera(
            uuid="cam-gate-2",
            device_uuid="dev-gate-2",
            address_id="9999999",
            stream_url="https://stream.example/gate2.ts",
            preview="https://img.example/gate2.jpg",
            title="Калитка",
            can_open=True,
            requires_premium_access=False,
        )
    )
    amb_defaults = _device_selection_schema(cams)({})
    assert "2976878:cam-gate" not in amb_defaults[CONF_SELECTED_DOORS]
    assert "9999999:cam-gate-2" not in amb_defaults[CONF_SELECTED_DOORS]


@pytest.mark.asyncio
async def test_ha_full_flow_entities_camera_options_reauth_unload(tmp_path: Path) -> None:
    hass = await _init_hass(tmp_path)
    try:
        cams = make_sample_cameras()
        profile = SputnikProfile(
            addresses=[SputnikAddress(address_id="2976878", title="ул. Тестовая")],
            cameras=[],
            raw={"addresses": [{"id": "2976878"}]},
        )

        fake_session = MagicMock(spec=aiohttp.ClientSession)
        with (
            patch("custom_components.sputnik.async_get_clientsession", return_value=fake_session),
            patch("custom_components.sputnik.config_flow.async_get_clientsession", return_value=fake_session),
            patch("custom_components.sputnik.config_flow.SputnikApiClient.async_apply", new=AsyncMock(return_value="req-123")),
            patch("custom_components.sputnik.config_flow.SputnikApiClient.async_confirm", new=AsyncMock(side_effect=[AuthError("bad code"), "jwt-token-1", "jwt-token-2"])),
            patch("custom_components.sputnik.config_flow.SputnikApiClient.async_get_profile", new=AsyncMock(return_value=profile)),
            patch("custom_components.sputnik.config_flow.SputnikApiClient.async_get_all_cameras", new=AsyncMock(return_value=cams)),
        ):
            result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
            result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input={"phone": "89991234567"})
            result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input={"auth_code": "0000", "resend_code": False})
            assert result["errors"]["base"] == "invalid_auth"
            result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input={"auth_code": "1234", "resend_code": False})
            assert result["step_id"] == "devices"

            with (
                patch("custom_components.sputnik.api.SputnikApiClient.async_get_profile", new=AsyncMock(return_value=profile)),
                patch("custom_components.sputnik.api.SputnikApiClient.async_get_all_cameras", new=AsyncMock(return_value=cams)),
                patch("custom_components.sputnik.api.SputnikApiClient.async_open_door", new=AsyncMock(return_value=None)) as open_mock,
                patch("custom_components.sputnik.api.SputnikApiClient.async_fetch_bytes", new=AsyncMock(side_effect=[(None, 403), (b"\xff\xd8\xff\xe0jpeg", 200)])),
            ):
                result = await hass.config_entries.flow.async_configure(
                    result["flow_id"],
                    user_input={
                        CONF_SELECTED_DOORS: ["2976878:cam-gate", "2976878:cam-magnet", "2976878:cam-ent2"],
                        CONF_SELECTED_CAMERAS: ["2976878:cam-gate", "2976878:cam-magnet", "2976878:cam-ent2", "2976878:cam-plain"],
                    },
                )
                await hass.async_block_till_done()
                assert result["type"] == FlowResultType.CREATE_ENTRY
                entry = result["result"]
                assert entry.state == ConfigEntryState.LOADED
                assert CONF_DOOR_MAP in entry.options
                assert entry.options[CONF_DOOR_MAP]["2976878:cam-magnet"]["device_uuid"] == "45a62d2e-4b27-454f-803f-d5c8e4d36c4b"
                assert open_mock.call_count == 0

                buttons = sorted(s.entity_id for s in hass.states.async_all() if s.entity_id.startswith("button."))
                cameras = sorted(s.entity_id for s in hass.states.async_all() if s.entity_id.startswith("camera."))
                assert buttons == ["button.sputnik_entrance_2", "button.sputnik_gate", "button.sputnik_magnet_gate"]
                assert cameras == ["camera.sputnik_camera", "camera.sputnik_entrance_2", "camera.sputnik_gate", "camera.sputnik_magnet_gate"]

                await hass.services.async_call("button", "press", {"entity_id": "button.sputnik_gate"}, blocking=True)
                await hass.services.async_call("button", "press", {"entity_id": "button.sputnik_magnet_gate"}, blocking=True)
                await hass.services.async_call("button", "press", {"entity_id": "button.sputnik_entrance_2"}, blocking=True)
                assert open_mock.call_count == 3

                cam_entity = hass.data["camera"].get_entity("camera.sputnik_gate")
                assert cam_entity is not None
                assert cam_entity.is_streaming is False
                # F19: Even within cooldown, confirmed 403 forces a single refresh & recovers JPEG
                assert await cam_entity.async_camera_image() == b"\xff\xd8\xff\xe0jpeg"
                assert await cam_entity.stream_source() == "https://stream.example/gate.ts"

                # Options Flow removes deselected entities
                opt_res = await hass.config_entries.options.async_init(entry.entry_id)
                opt_res = await hass.config_entries.options.async_configure(
                    opt_res["flow_id"],
                    user_input={
                        CONF_SELECTED_DOORS: ["2976878:cam-gate"],
                        CONF_SELECTED_CAMERAS: ["2976878:cam-gate", "2976878:cam-plain"],
                    },
                )
                await hass.async_block_till_done()
                assert opt_res["type"] == FlowResultType.CREATE_ENTRY
                assert [s.entity_id for s in hass.states.async_all() if s.entity_id.startswith("button.")] == ["button.sputnik_gate"]
                assert sorted(s.entity_id for s in hass.states.async_all() if s.entity_id.startswith("camera.")) == ["camera.sputnik_camera", "camera.sputnik_gate"]

                # Reauth preserves options & CONF_DOOR_MAP
                reauth_res = await hass.config_entries.flow.async_init(
                    DOMAIN,
                    context={"source": config_entries.SOURCE_REAUTH, "entry_id": entry.entry_id},
                    data=entry.data,
                )
                reauth_res = await hass.config_entries.flow.async_configure(reauth_res["flow_id"], user_input={})
                reauth_res = await hass.config_entries.flow.async_configure(reauth_res["flow_id"], user_input={"auth_code": "1234", "resend_code": False})
                await hass.async_block_till_done()
                assert reauth_res["type"] == FlowResultType.ABORT
                assert reauth_res["reason"] == "reauth_successful"
                assert entry.data[CONF_JWT] == "jwt-token-2"
                assert entry.options[CONF_SELECTED_DOORS] == ["2976878:cam-gate"]
                assert entry.options[CONF_DOOR_MAP]["2976878:cam-magnet"]["device_uuid"] == "45a62d2e-4b27-454f-803f-d5c8e4d36c4b"

                assert await hass.config_entries.async_unload(entry.entry_id)
                assert entry.state == ConfigEntryState.NOT_LOADED
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_f14_f15_f16_f17_f18_f19_runtime_protections(tmp_path: Path) -> None:
    hass = await _init_hass(tmp_path)
    try:
        cams = make_sample_cameras()
        # F17: Camera loses access dynamically
        cams_premium_locked = make_sample_cameras()
        cams_premium_locked[0].requires_premium_access = True
        # F14: Door has can_open=False in fresh API response
        cams_door_disabled = make_sample_cameras()
        cams_door_disabled[0].can_open = False
        # F15: Device UUID mismatch (substitution attempt)
        cams_uuid_mismatch = make_sample_cameras()
        cams_uuid_mismatch[0].device_uuid = "wrong-uuid"

        profile = SputnikProfile(addresses=[SputnikAddress(address_id="2976878", title="ул. Тестовая")])
        entry = config_entries.ConfigEntry(
            version=1,
            minor_version=1,
            domain=DOMAIN,
            title="Sputnik (+7***4567)",
            data={CONF_PHONE: "+79991234567", CONF_JWT: "saved-jwt"},
            options={
                CONF_SELECTED_DOORS: ["2976878:cam-gate"],
                CONF_SELECTED_CAMERAS: ["2976878:cam-gate"],
                CONF_DEVICE_TITLES: {"2976878:cam-gate": "Калитка"},
                CONF_DOOR_MAP: {
                    "2976878:cam-gate": {
                        "address_id": "2976878",
                        "device_uuid": "dev-gate",
                        "title": "Калитка",
                    }
                },
            },
            source="user",
            unique_id="+79991234567",
            discovery_keys={},
            subentries_data=None,
        )
        fake_session = MagicMock(spec=aiohttp.ClientSession)
        get_cams_mock = AsyncMock(
            side_effect=[
                cams,                 # initial setup
                cams_door_disabled,   # F14: fresh check before open -> can_open=False
                cams_uuid_mismatch,   # F15: fresh check -> uuid mismatch
                ApiError("down"),     # F14: API down -> forbid open, no stale fallback
                cams_premium_locked,  # F17: camera becomes premium-locked
                cams,                 # recovery
                AuthError("401"),     # F18: immediate reauth on 401
            ]
        )
        open_mock = AsyncMock(return_value=None)

        with (
            patch("custom_components.sputnik.async_get_clientsession", return_value=fake_session),
            patch("custom_components.sputnik.api.SputnikApiClient.async_get_profile", new=AsyncMock(return_value=profile)),
            patch("custom_components.sputnik.api.SputnikApiClient.async_get_all_cameras", new=get_cams_mock),
            patch("custom_components.sputnik.api.SputnikApiClient.async_open_door", new=open_mock),
        ):
            await hass.config_entries.async_add(entry)
            await hass.async_block_till_done()
            btn = hass.data["button"].get_entity("button.sputnik_gate")
            cam = hass.data["camera"].get_entity("camera.sputnik_gate")

            # F14: fresh fetch sees can_open=False -> raises, no open_door
            btn._last_press = 0.0
            with pytest.raises(HomeAssistantError):
                await btn.async_press()
            assert open_mock.call_count == 0

            # F15: device_uuid mismatch -> raises, no open_door
            btn._last_press = 0.0
            with pytest.raises(HomeAssistantError):
                await btn.async_press()
            assert open_mock.call_count == 0

            # F14: API unavailable -> raises, no stale cache fallback
            btn._last_press = 0.0
            with pytest.raises(HomeAssistantError):
                await btn.async_press()
            assert open_mock.call_count == 0

            # F17: Camera dynamically becomes premium-locked -> unavailable, image/stream return None
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            assert hass.states.get("camera.sputnik_gate").state == "unavailable"
            assert await cam.async_camera_image() is None
            assert await cam.stream_source() is None

            # F16: Options Flow keeps unavailable device with (Недоступно) and preserves selection
            opt_res = await hass.config_entries.options.async_init(entry.entry_id)
            assert opt_res["type"] == FlowResultType.FORM
            cam_sel = next(
                v for k, v in opt_res["data_schema"].schema.items() if getattr(k, "schema", None) == CONF_SELECTED_CAMERAS
            )
            assert any(opt["value"] == "2976878:cam-gate" and "(Недоступно)" in opt["label"] for opt in cam_sel.config["options"])

            # Recovery
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            assert hass.states.get("camera.sputnik_gate").state != "unavailable"

            # F19: Coalescing parallel refreshes
            entry.runtime_data.last_refresh_monotonic = 0.0
            await asyncio.gather(
                entry.runtime_data.async_refresh_cameras(force=False),
                entry.runtime_data.async_refresh_cameras(force=False),
            )
            # Only 1 refresh executed due to lock + cooldown; the 2nd coalesced and hit AuthError? Wait:
            # 7th item in side_effect was AuthError("401") -> triggers immediate Reauth!
            await hass.async_block_till_done()
            flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
            assert sum(1 for f in flows if f["context"]["source"] == config_entries.SOURCE_REAUTH) == 1
    finally:
        await hass.async_stop()
