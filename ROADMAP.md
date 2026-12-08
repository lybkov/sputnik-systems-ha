# ROADMAP.md — Дорожная карта проекта Sputnik

## M1 — Исследование и PoC (завершён)
- [x] Исследование открытых источников (`NikolaBoyko/homeassistant-sputnik`, HA HomeKit Bridge).
- [x] Подтверждение контракта REST API (`auth2/*`, `account/settings`, `addresses/{id}/cameras`, `open_door`).
- [x] Проверка доступности медиапотоков (`preview` JPEG, `preview_mp4`, `stream_url` MPEG-TS 1280×720).

## M2 — Интеграция Home Assistant (HACS) (реализован)
- [x] Интеграция `custom_components/sputnik` на базе `NikolaBoyko/homeassistant-sputnik`.
- [x] `Config Flow`, `Options Flow`, `reauth`, 3 кнопки и 4 камеры.

## M2.1 — Стабилизация (выполнен, замечания перенесены)
- [x] Устранение части замечаний M2.

## M2.2 — Финальное исправление (текущий)
- [x] Закрытие всех замечаний `F14`–`F22` (актуальная проверка перед открытием, динамический Premium, немедленный Reauth при 401, обезличенные логи, `requirements-test.txt`).
- [x] Комплексное саморевью и регрессионное тестирование (`tests/test_sputnik.py`).

## M3 — HomeKit Bridge и голосовой сценарий HomePod / Siri (ожидает)
- [ ] Подключение HomeKit Bridge (`mode: accessory`) в Home Assistant.
- [ ] Проверка воспроизведения 4 камер в Apple Home.
- [ ] Проверка голосовых команд Siri на HomePod / iPhone («Открой калитку», «Открой калитку Магнит», «Открой подъезд 2»).
