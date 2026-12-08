# ARCHITECTURE.md — Архитектура интеграции Sputnik (M2)

## Структура интеграции

`custom_components/sputnik/`:
- `__init__.py` — инициализация `ConfigEntry`, создание `SputnikApiClient` на базе `async_get_clientsession(hass)`, запуск `SputnikCoordinator`, подписка на обновление опций (`async_reload`) и выгрузка платформ (`button`, `camera`).
- `api.py` — асинхронный клиент REST API (`aiohttp`), подпись `X-Sign` (HMAC-SHA256), нормализация и маскирование телефонов/токенов, обработка HTTP `401`/`403`/`422`/`429`/`5xx` и `Retry-After`, безопасный повтор только для `GET`-запросов.
- `coordinator.py` — `DataUpdateCoordinator` с интервалом 60 с; при `AuthError` инициирует `ConfigEntryAuthFailed` (штатный `reauth`).
- `config_flow.py` — `SputnikConfigFlow` (шаги `user`, `confirm`, `devices`, `reauth_confirm`, `reauth_code`) с защитой от частой отправки SMS и `SputnikOptionsFlow` для изменения набора дверей и камер без повторной авторизации.
- `button.py` — `ButtonEntity` для выбранных дверей с проверкой актуального наличия в `coordinator.data` (`unavailable` при отсутствии/ошибке API), проверкой `can_open`, `asyncio.Lock` на каждую дверь, защитой от случайных повторных нажатий и без автоматических повторов `open_door`.
- `camera.py` — `Camera` с `CameraEntityFeature.STREAM`, штатным состоянием `is_streaming`, получением JPEG-снимков через `preview` с обновлением просроченных ссылок по ограничению частоты запросов (10 с) и без фоновой трансляции.
- `const.py` — константы домена, таймауты, интервалы, маппинг `SUGGESTED_OBJECT_IDS`.

## Поток данных и безопасность

1. **Авторизация**: `auth2/apply` -> SMS -> `auth2/{request_id}/confirm` -> `jwt` сохраняется в `ConfigEntry.data`.
2. **Сеть и TLS**: используется штатная HTTP-сессия Home Assistant с проверкой TLS и таймаутом `15 с`.
3. **Маскирование**: в логах и заголовках `ConfigEntry` не выводятся JWT, SMS-коды, полные номера телефонов и приватные URL камер.
4. **Открытие двери**: выполняется только по явному `async_press`, без запуска при старте/перезагрузке HA и без фиктивного состояния двери.
5. **Камеры**: потоки не запускаются в фоне без зрителей и не записываются на диск; камеры с `requires_premium_access: true` исключены по умолчанию.

## Совместимость с HomeKit и Siri

- Камеры (`camera.sputnik_*`) готовы к экспорту через `HomeKit Bridge` в режиме `accessory`.
- Кнопки (`button.sputnik_*`) не маскируются под `switch` или фиктивный `lock`; для голосового вызова через Siri/HomePod используется штатный механизм Apple Shortcuts / сервисов Home Assistant (`button.press`).
