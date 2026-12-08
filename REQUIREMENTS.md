# REQUIREMENTS.md — Sputnik (M2.1)

## Цель этапа M2.1

Обеспечить стабильность HACS-интеграции `sputnik` для Home Assistant (`>= 2026.2.0`, Python `>= 3.12`):
- Авторизация по номеру телефона (`+7`, `7`, `8`) и SMS через GUI (`Config Flow`) с поддержкой `reauth`.
- Выбор дверей и камер через GUI при настройке и в `Options Flow`.
- 3 кнопки открытия дверей (`ButtonEntity`): `button.sputnik_gate`, `button.sputnik_magnet_gate`, `button.sputnik_entrance_2`.
- 4 камеры (`CameraEntity` + `CameraEntityFeature.STREAM`): `camera.sputnik_gate`, `camera.sputnik_magnet_gate`, `camera.sputnik_entrance_2`, `camera.sputnik_camera`.
- Исключение Premium-камер (`requires_premium_access: true`) по умолчанию.
- Подготовка документации по настройке HomeKit Bridge и голосовых команд Siri.

## Ограничения

- Без Яндекс/Алисы, Docker, сторонних облачных посредников, отдельного backend и БД.
- Без истории посещений, звонков, записи видео и видеоархива.
- Без фиктивных состояний дверей (`Open`/`Closed`) и без маскировки дверей под `switch`.
- Без автоматических повторов команды `open_door`.
- Без секретов, токенов, номеров телефонов, SMS-кодов и приватных URL камер в репозитории, логах и архивах.
