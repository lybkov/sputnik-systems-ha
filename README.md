# Nash dom (Sputnik) — Home Assistant Integration (M2)

Интеграция Home Assistant (HACS) для управления домофонами и камерами приложения «Наш дом» («Спутник»). Основана на [NikolaBoyko/homeassistant-sputnik](https://github.com/NikolaBoyko/homeassistant-sputnik) (MIT License).

## Требования совместимости

- **Home Assistant**: `>= 2026.2.0` (подтверждено тестированием на `2026.2.3`)
- **Python**: `>= 3.12` (тестирование на `3.13`)

## Запуск автотестов

```bash
python3.13 -m venv .venv-test
.venv-test/bin/pip install -r requirements-test.txt
.venv-test/bin/pytest tests/test_sputnik.py -v
```

## Возможности

- Авторизация по номеру телефона (`+7`, `7`, `8`) и SMS через GUI (`Config Flow`).
- Повторный запрос SMS-кода с защитой от частых запросов.
- Сохранение JWT в `ConfigEntry` и штатный `reauth` при истечении сессии без потери сущностей.
- Выбор дверей и камер через GUI при настройке и в `Options Flow`.
- 3 кнопки открытия дверей (`ButtonEntity`):
  - `button.sputnik_gate` — Калитка
  - `button.sputnik_magnet_gate` — Калитка Магнит
  - `button.sputnik_entrance_2` — Подъезд 2
- 4 камеры с прямой трансляцией (`CameraEntity` + `CameraEntityFeature.STREAM`) и снимками `preview`:
  - `camera.sputnik_gate` — Калитка
  - `camera.sputnik_magnet_gate` — Калитка Магнит
  - `camera.sputnik_entrance_2` — Подъезд 2
  - `camera.sputnik_camera` — Камера
- Автоматическое исключение Premium-камер (`requires_premium_access: true`) по умолчанию.

## Установка через HACS

1. Откройте **HACS -> Интеграции -> Пользовательские репозитории**.
2. Добавьте URL репозитория с типом **Интеграция** (`Integration`).
3. Установите **Nash dom (Sputnik)** и перезапустите Home Assistant.
4. Перейдите в **Настройки -> Устройства и службы -> Добавить интеграцию -> Nash dom (Sputnik)**.

### Ручная установка

Скопируйте каталог `custom_components/sputnik` в `<config>/custom_components/sputnik` и перезапустите Home Assistant.

## Настройка через GUI

1. Введите номер телефона, используемый в приложении «Наш дом».
2. Введите код из SMS (при необходимости отметьте «Отправить код повторно»).
3. Выберите двери и камеры (Premium-камеры не выбраны по умолчанию).
4. Для последующего изменения списка устройств откройте **Настроить** (`Options Flow`) на карточке интеграции.

## Пример карточки Lovelace

```yaml
type: vertical-stack
cards:
  - type: entities
    title: Sputnik — Управление домофонами
    entities:
      - entity: button.sputnik_gate
        name: Калитка
      - entity: button.sputnik_magnet_gate
        name: Калитка Магнит
      - entity: button.sputnik_entrance_2
        name: Подъезд 2
  - type: grid
    columns: 2
    square: false
    cards:
      - type: picture-entity
        entity: camera.sputnik_gate
        name: Калитка
        camera_view: auto
      - type: picture-entity
        entity: camera.sputnik_magnet_gate
        name: Калитка Магнит
        camera_view: auto
      - type: picture-entity
        entity: camera.sputnik_entrance_2
        name: Подъезд 2
        camera_view: auto
      - type: picture-entity
        entity: camera.sputnik_camera
        name: Камера
        camera_view: auto
```

## Подготовка к HomeKit Bridge и Siri (HomePod)

### 1. Экспорт камер в Apple Home

Для каждой камеры требуется отдельный экземпляр **HomeKit Bridge** в режиме `accessory` (штатное требование HomeKit для `camera` в Home Assistant):

```yaml
homekit:
  - name: Sputnik Gate Camera
    mode: accessory
    filter:
      include_entities:
        - camera.sputnik_gate
  - name: Sputnik Magnet Gate Camera
    mode: accessory
    filter:
      include_entities:
        - camera.sputnik_magnet_gate
  - name: Sputnik Entrance 2 Camera
    mode: accessory
    filter:
      include_entities:
        - camera.sputnik_entrance_2
  - name: Sputnik Camera
    mode: accessory
    filter:
      include_entities:
        - camera.sputnik_camera
```

После перезапуска Home Assistant отсканируйте QR-коды мостов в приложении «Дом» на iPhone.

### 2. Голосовое открытие дверей через Siri (Apple Shortcuts)

HomeKit Bridge не экспортирует сущности `button` напрямую как HomeKit-аксессуары, а маскировка дверей под `switch` или фиктивный `lock` не используется.

Рекомендуемый штатный способ для Siri / HomePod — **Быстрые команды (Apple Shortcuts)** с приложением Home Assistant на iPhone:

1. Откройте приложение **Команды (Shortcuts)** на iPhone.
2. Создайте три команды с названиями, совпадающими с голосовыми фразами:
   - **Открой калитку** -> действие Home Assistant `Call Service` (`button.press`) для `button.sputnik_gate`.
   - **Открой калитку Магнит** -> действие Home Assistant `Call Service` (`button.press`) для `button.sputnik_magnet_gate`.
   - **Открой подъезд 2** -> действие Home Assistant `Call Service` (`button.press`) для `button.sputnik_entrance_2`.
3. Настройка на HomePod: включите «Личные запросы» (Personal Requests) в настройках HomePod. Физическая проверка голосовых команд на HomePod запланирована на этап M3.

## Ограничения

- API не отдаёт фактическое состояние двери («Открыта»/«Закрыта»).
- Механизм автоматического обновления JWT не обнаружен; при истечении токена запускается повторная SMS-авторизация (`reauth`).
- Запись видео, видеоархив и звонки не поддерживаются.
