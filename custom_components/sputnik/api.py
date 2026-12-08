from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import ssl
import time
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from .const import (
    DEFAULT_APP_NAME,
    DEFAULT_APP_VERSION,
    DEFAULT_BASE_URL,
    JWT_HEADER,
    REQUEST_TIMEOUT_SECONDS,
    SIGN_HEADER,
    SIGN_SECRET,
    _LOGGER,
)

RATE_LIMIT_CODE = 11005
_PHONE_RE = re.compile(r"^\+7\d{10}$")


class ApiError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: int | str | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.retry_after = retry_after


class AuthError(ApiError):
    pass


class RateLimitError(ApiError):
    pass


class DoorPermissionError(ApiError):
    pass


class RequestTimeoutError(ApiError):
    pass


@dataclass
class SputnikAddress:
    address_id: str
    title: str = ""


@dataclass
class SputnikCamera:
    uuid: str
    device_uuid: str
    address_id: str = ""
    stream_url: str = ""
    preview: str = ""
    preview_mp4: str = ""
    title: str = ""
    can_open: bool = False
    requires_premium_access: bool = False

    @property
    def key(self) -> str:
        return f"{self.address_id}:{self.uuid}"


@dataclass
class SputnikProfile:
    addresses: list[SputnikAddress] = field(default_factory=list)
    cameras: list[SputnikCamera] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def address_id(self) -> str:
        return self.addresses[0].address_id if self.addresses else ""


def normalize_phone(raw: str) -> str | None:
    digits = "".join(ch for ch in raw if ch.isdigit())
    if len(digits) == 11 and digits[0] in ("7", "8"):
        normalized = f"+7{digits[1:]}"
    elif len(digits) == 10:
        normalized = f"+7{digits}"
    else:
        return None
    return normalized if _PHONE_RE.match(normalized) else None


def mask_phone(phone: str) -> str:
    digits = "".join(ch for ch in phone if ch.isdigit())
    if len(digits) <= 4:
        return "***"
    return f"+{digits[0]}***{digits[-4:]}"


def mask_token(token: str) -> str:
    if not token or len(token) < 12:
        return "***"
    return f"{token[:6]}...{token[-4:]}"


def _parse_retry_after(header_val: str | None) -> float | None:
    if not header_val:
        return None
    try:
        val = float(header_val.strip())
        return val if val > 0 else None
    except ValueError:
        return None


class SputnikApiClient:
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        jwt: str = "",
        app_version: str = DEFAULT_APP_VERSION,
        app_name: str = DEFAULT_APP_NAME,
        phone: str = "",
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self.jwt = jwt
        self.app_version = app_version
        self.app_name = app_name
        self.phone = phone
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._session = session
        self._owns_session = session is None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            connector = aiohttp.TCPConnector(ssl=ssl.create_default_context())
            self._session = aiohttp.ClientSession(timeout=self._timeout, connector=connector)
            self._owns_session = True
        return self._session

    async def close(self) -> None:
        if self._owns_session and self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None

    def _sign(self, phone: str, ts: int) -> str:
        message = f"{phone}-{ts}"
        return hmac.new(SIGN_SECRET.encode(), message.encode(), hashlib.sha256).hexdigest().lower()

    def _headers(self, sign_phone: str | None = None, sign_ts: int | None = None) -> dict[str, str]:
        headers = {
            "X-App-Version": self.app_version,
            "X-App-Name": self.app_name,
            "Accept": "application/json",
        }
        if self.jwt:
            headers[JWT_HEADER] = self.jwt
        if sign_phone is not None:
            ts = int(time.time()) if sign_ts is None else sign_ts
            headers[SIGN_HEADER] = self._sign(sign_phone, ts)
        return headers

    async def _request(
        self,
        method: str,
        endpoint: str,
        *,
        operation: str = "api_request",
        json_body: Any = None,
        query: dict[str, str] | None = None,
        sign_phone: str | None = None,
        sign_ts: int | None = None,
        retry_safe: bool = False,
        forbidden_is_permission: bool = False,
    ) -> Any:
        session = await self._get_session()
        url = f"{self._base_url}/{endpoint.lstrip('/')}"
        headers = self._headers(sign_phone=sign_phone, sign_ts=sign_ts)
        attempts = 2 if retry_safe else 1

        for attempt in range(attempts):
            try:
                async with session.request(
                    method, url, headers=headers, json=json_body, params=query, timeout=self._timeout
                ) as resp:
                    if resp.status == 401:
                        raise AuthError(f"{operation}: authentication rejected (HTTP 401)", status=401)
                    if resp.status == 403:
                        if forbidden_is_permission:
                            raise DoorPermissionError(f"{operation}: permission denied (HTTP 403)", status=403)
                        raise AuthError(f"{operation}: authentication rejected (HTTP 403)", status=403)

                    body = await _read_json(resp)
                    _LOGGER.debug("%s -> %s", operation, resp.status)

                    if resp.status == 429:
                        err_code = body.get("code") if isinstance(body, dict) else None
                        retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
                        raise RateLimitError(
                            f"{operation}: rate limited (HTTP 429)",
                            status=429,
                            code=err_code or RATE_LIMIT_CODE,
                            retry_after=retry_after,
                        )

                    if resp.status >= 500 and attempt + 1 < attempts:
                        await asyncio.sleep(0.5)
                        continue

                    if not resp.ok:
                        err_code = body.get("code") if isinstance(body, dict) else None
                        raise ApiError(
                            f"{operation} failed (HTTP {resp.status})",
                            status=resp.status,
                            code=err_code,
                        )
                    return body if body is not None else {}

            except (AuthError, RateLimitError, DoorPermissionError):
                raise
            except TimeoutError:
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.5)
                    continue
                raise RequestTimeoutError(f"{operation} timed out") from None
            except aiohttp.ClientError as err:
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.5)
                    continue
                raise ApiError(f"{operation} network error: {type(err).__name__}") from None

        raise ApiError(f"{operation} failed")

    async def async_apply(self, phone: str) -> str:
        self.phone = phone
        self.jwt = ""
        ts = int(time.time())
        data = await self._request(
            "POST",
            "auth2/apply",
            operation="auth_apply",
            json_body={
                "phone": phone,
                "locale": "ru",
                "platform": self.app_name,
                "app": "default",
                "time": ts,
            },
            sign_phone=phone,
            sign_ts=ts,
        )
        request_id = _first(data, "request_id")
        if not request_id:
            raise AuthError("auth_apply: missing request_id")
        return str(request_id)

    async def async_confirm(self, request_id: str, auth_code: str) -> str:
        ts = int(time.time())
        data = await self._request(
            "POST",
            f"auth2/{request_id}/confirm",
            operation="auth_confirm",
            json_body={
                "request_id": request_id,
                "auth_code": auth_code,
                "platform": self.app_name,
                "app": "default",
                "phone": self.phone,
                "time": ts,
            },
            sign_phone=self.phone,
            sign_ts=ts,
        )
        jwt = _first(data, "jwt")
        if not jwt:
            raise AuthError("auth_confirm: missing jwt")
        self.jwt = str(jwt)
        return self.jwt

    async def async_get_profile(self) -> SputnikProfile:
        data = await self._request(
            "GET",
            "account/settings",
            operation="get_profile",
            retry_safe=True,
        )
        raw = _as_dict(data)
        profile = SputnikProfile(raw=raw)
        for addr in raw.get("addresses") or []:
            addr_id = _first(addr, "id", "addressId")
            if addr_id:
                profile.addresses.append(
                    SputnikAddress(
                        address_id=str(addr_id),
                        title=str(_first(addr, "title", "fullAddress") or ""),
                    )
                )
        default_aid = profile.address_id
        profile.cameras = _parse_cameras(raw.get("cameras") or [], default_aid)
        return profile

    async def async_get_cameras(self, address_id: str) -> list[SputnikCamera]:
        data = await self._request(
            "GET",
            f"addresses/{address_id}/cameras",
            operation="get_cameras",
            query={"version": "2", "list": "all", "order": "main_screen"},
            retry_safe=True,
            forbidden_is_permission=True,
        )
        if isinstance(data, list):
            items = data
        else:
            d = _as_dict(data)
            items = d.get("cameras") or d.get("items") or []
        return _parse_cameras(items, address_id)

    async def async_get_all_cameras(self, profile: SputnikProfile) -> list[SputnikCamera]:
        if profile.addresses:
            result: list[SputnikCamera] = []
            seen: set[str] = set()
            for addr in profile.addresses:
                for cam in await self.async_get_cameras(addr.address_id):
                    if cam.key not in seen:
                        seen.add(cam.key)
                        result.append(cam)
            return result
        return list(profile.cameras)

    async def async_open_door(
        self, address_id: str, device_uuid: str, producer: str = "app"
    ) -> None:
        await self._request(
            "POST",
            f"addresses/{address_id}/devices/{device_uuid}/open_door",
            operation="open_door",
            json_body={"widget": False, "producer": producer},
            retry_safe=False,
            forbidden_is_permission=True,
        )

    async def async_fetch_bytes(self, url: str) -> tuple[bytes | None, int | None]:
        if not url:
            return None, None
        session = await self._get_session()
        try:
            async with session.get(url, timeout=self._timeout) as resp:
                if resp.ok:
                    return await resp.read(), resp.status
                return None, resp.status
        except (aiohttp.ClientError, TimeoutError):
            return None, None


def _parse_cameras(items: Any, address_id: str) -> list[SputnikCamera]:
    if not isinstance(items, list):
        return []
    cameras: list[SputnikCamera] = []
    for cam in items:
        if not isinstance(cam, dict):
            continue
        uuid = str(_first(cam, "uuid", "id") or "")
        if not uuid:
            continue
        cam_aid = str(_first(cam, "address_id", "addressId") or address_id)
        cameras.append(
            SputnikCamera(
                uuid=uuid,
                device_uuid=str(_first(cam, "device_uuid", "deviceSerial") or ""),
                address_id=cam_aid,
                stream_url=str(_first(cam, "stream_url") or ""),
                preview=str(_first(cam, "preview", "thumb") or ""),
                preview_mp4=str(_first(cam, "preview_mp4") or ""),
                title=str(_first(cam, "title") or ""),
                can_open=bool(cam.get("can_open", False)),
                requires_premium_access=bool(cam.get("requires_premium_access", False)),
            )
        )
    return cameras


async def _read_json(resp: aiohttp.ClientResponse) -> Any:
    try:
        raw = await resp.text()
    except Exception:  # noqa: BLE001
        return {}
    if raw.strip():
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {}
    return {}


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return {"items": value}
    return {}


def _first(obj: Any, *keys: str) -> Any:
    if not isinstance(obj, dict):
        return None
    for key in keys:
        if key in obj and obj[key] not in (None, ""):
            return obj[key]
    return None
