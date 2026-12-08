# API.md — Исследованный API «Спутник» («Наш дом»)

Источник: мобильный REST API, подтверждённый в [NikolaBoyko/homeassistant-sputnik](https://github.com/NikolaBoyko/homeassistant-sputnik) и проверенный запросами к серверу.

- **Базовый URL:** `https://api-mobile-gorod.sputnik.systems/api/mobile/v2/`
- **Транспорт:** HTTPS (TLS).
- **Обязательные заголовки:**
  - `X-App-Version`: `6.29.5(454)`
  - `X-App-Name`: `android`
  - `jwt`: `<JWT-токен>` (для авторизованных запросов)
  - `X-Sign`: `HMAC-SHA256("<phone>-<unix_seconds>", SIGN_SECRET)` в lowercase hex (для запросов `auth2/*`)

## Таблица операций

| Операция | Приоритет | Метод и путь | Авторизация | Статус подтверждения |
| --- | --- | --- | --- | --- |
| Авторизация по номеру телефона | P0 | `POST auth2/apply` | `X-Sign` | Подтверждено практически (`T02` PASS) |
| Подтверждение авторизации | P0 | `POST auth2/{request_id}/confirm` | `X-Sign` | Подтверждено практически (`T02` PASS) |
| Получение списка доступных домофонов | P0 | `GET account/settings` и `GET addresses/{address_id}/cameras?version=2&list=all&order=main_screen` | `jwt` | Подтверждено практически (`T03` PASS; эндпоинт `cameras` возвращает JSON-массив объектов с `uuid`, `device_uuid`, `title`, `can_open`) |
| Открытие двери без входящего звонка | P0 | `POST addresses/{address_id}/devices/{device_uuid}/open_door` | `jwt` | Подтверждено практически (`T05` PASS) |
| Сохранение сессии | P0 | Локальное сохранение `jwt` (`~/.config/sputnik_poc/session.json`, `0600`) | — | Реализовано в PoC |
| Обновление сессии | P0 | Механизм refresh-токена в публичных источниках не обнаружен | — | При истечении `jwt` (`401`/`403`) требуется повторный `login` |
| Получение состояния двери | P1 | Не обнаружено | — | API не предоставляет состояние открытия/закрытия двери |
| Проверка доступности сервиса | P1 | `GET account/settings` (ожидается HTTP 401 без токена или HTTP 200 с валидным `jwt`) | Опционально | Проверено практически (`T01` PASS) |

## Форматы запросов (по референсу)

- `POST auth2/apply`: `{"phone": "+7...", "locale": "ru", "platform": "android", "app": "default", "time": <unix>}` -> `{"request_id": "..."}`
- `POST auth2/{request_id}/confirm`: `{"request_id": "...", "auth_code": "1234", "platform": "android", "app": "default", "phone": "+7...", "time": <unix>}` -> `{"jwt": "..."}`
- `POST addresses/{address_id}/devices/{device_uuid}/open_door`: `{"widget": false, "producer": "app"}`

## Коды ошибок

- `401` / `403` — отсутствует или недействителен `jwt` (проверено практически: `HTTP/2 401`).
- `422` — некорректные query-параметры (например, пустой `list` в `cameras`).
- `429` — превышение лимита запросов (в т.ч. код `11005` в теле ответа).

## Подтверждённые медиа-поля (`GET addresses/{id}/cameras`)

- Разрешение: `1280x720`.
- `preview`: статичный снимок JPEG по HTTPS (`HTTP 200`, `image/jpeg`).
- `preview_mp4`: видеопревью MP4 по HTTPS (`HTTP 200`, `video/mp4`).
- `stream_url`: прямая трансляция MPEG-TS по HTTPS (`HTTP 200`, `video/mp2t`).
- `requires_premium_access`: булев флаг ограничения доступа (4 камеры без Premium, 2 с Premium).

