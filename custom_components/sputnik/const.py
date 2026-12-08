from __future__ import annotations

import logging

DOMAIN = "sputnik"

_LOGGER = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api-mobile-gorod.sputnik.systems/api/mobile/v2/"
DEFAULT_APP_VERSION = "6.29.5(454)"
DEFAULT_APP_NAME = "android"

SIGN_HEADER = "X-Sign"
SIGN_SECRET = "vYYGXkqpbFfLM1MEsk7Tmyn2s22MVQ3N9riBfVnap77qrx4L"
JWT_HEADER = "jwt"

SCAN_INTERVAL_SECONDS = 60
CAMERA_REFRESH_COOLDOWN_SECONDS = 10.0
CAMERA_STREAM_STALE_SECONDS = 15.0
REQUEST_TIMEOUT_SECONDS = 15.0
SMS_COOLDOWN_SECONDS = 60.0
DOOR_PRESS_COOLDOWN_SECONDS = 2.0

CONF_PHONE = "phone"
CONF_JWT = "jwt"
CONF_BASE_URL = "base_url"
CONF_APP_VERSION = "app_version"
CONF_APP_NAME = "app_name"
CONF_SELECTED_DOORS = "selected_doors"
CONF_SELECTED_CAMERAS = "selected_cameras"
CONF_DEVICE_TITLES = "device_titles"
CONF_DOOR_MAP = "door_map"

DEFAULT_DOOR_TITLES = frozenset({"Калитка", "Калитка Магнит", "Подъезд 2", "Подъезд №2"})
DEFAULT_CAMERA_TITLES = frozenset({"Калитка", "Калитка Магнит", "Подъезд 2", "Подъезд №2", "Камера"})

SUGGESTED_OBJECT_IDS: dict[str, str] = {
    "Калитка": "sputnik_gate",
    "Калитка Магнит": "sputnik_magnet_gate",
    "Подъезд 2": "sputnik_entrance_2",
    "Подъезд №2": "sputnik_entrance_2",
    "Камера": "sputnik_camera",
}
