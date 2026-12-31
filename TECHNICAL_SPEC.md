# Техническое задание / AI maintainer guide — Lokio HA SIP

## 0. Назначение, область и контракт

Сохранить функциональность VoIP Stack Home Assistant v2026.12.2 и расширить её для настенных панелей/домофонов. Актуальный релиз: **1.0.6** (стандартные push-уведомления). Проект не является новой независимой PBX: upstream остаётся источником SIP, PBX, HA-устройств, авторизации, состояния телефонов и штатного видео/звука. Домен HA остаётся `voip_stack`, config entries, сущности, event schema, WS API и модель звонков upstream не переименовывать. Репозиторий `lokio-ha-sip`. Исходник: https://github.com/n-IA-hane/esphome-intercom/tree/v2026.12.2 . Внешние зависимости и лицензии сохранять.

Цель: вызов с любой разрешённой локальной панели или совместимого прямого SIP-домофона на конкретный браузерный аккаунт; до ответа показывать видео вызывающего, после ответа продолжать штатный звонок. Никаких жёстких номеров, IP, HA device_id, URL, токенов, секретов и фиксированных персональных контактов. Примеры используют условные номера. Видеозапись не хранится.

## 1. Как воспроизвести проект

1. Получить точный tag v2026.12.2 upstream. Сохранить LICENSE и THIRD_PARTY_NOTICES.md, исходные заголовки файлов.
2. Сравнить хеши исходной интеграции с upstream-manifest.json (Git blob SHA-1, включая размер). Для сборки использовать tools/build_release.py. Не менять хеши для обхода несовпадения.
3. Наложить ровно 27 файлов из package/custom_components/voip_stack/. Дополнительно применить локальный `custom_components/voip_stack/manifest.json`: разрешены изменения name, version, documentation, issue_tracker, codeowners. Не менять domain, зависимости и остальные настройки. Локальные brand/icon.png и brand/icon@2x.png заменяют исходные изображения. Все прочие файлы и API регистрации модуля оставить upstream. Полное производное дерево находится в корневом custom_components/voip_stack/; overlay в package/ является источником воспроизводимых изменений. При доработках синхронизировать оба дерева через сборщик, не оставлять расхождений.
4. Для анализа и модификаций использовать отдельное рабочее дерево с полным upstream; искать определения и вызовы существующих функций до изменений. Не заменять целые модули новым кодом без диффа.
5. Патчи делать минимальными и совместимыми с текущим интерфейсом. Сохранить существующий локальный формат preferences. Не добавлять жёсткие привязки под конкретные устройства. После изменения обновить документацию, версии задействованных JS и тесты. При переходе на новый upstream повторить дифф и интеграционные проверки; это не автоматическое обновление.

## 2. Карта файлов

Относительно package/custom_components/voip_stack/:

| Файл | Ответственность |
|---|---|
| drivers/sip/early_video_policy.py | direct_h264_offer: отбор прямого аутентифицированного SIP H.264 источника |
| drivers/sip/sip_listener.py | provisional SIP 180/183, отсрочка только для установленного узкого профиля YATE |
| drivers/sip/media_stream.py | точка пассивной передачи принятого RTP в early preview, корректное отключение tap |
| ha/web/early_sip_video.py | SipPreview: владение native leg, пассивная сборка H.264 access units, диагностика и cleanup |
| ha/web/early_video_preview.py | авторизованный WS протокол, роль отправителя/приёмника, слоты, ограниченные очереди, таймауты |
| ha/web/websocket_api.py | регистрация websocket_early_video и сохранение прежних команд |
| frontend/voip-stack-card.js | телефонная карточка, WebCodecs VP8/H.264, согласие Early Video, общий receiver, recovery и Destination |
| frontend/voip-stack-popup.js | глобальный входящий popup, входящий рингтон и закрытие, card-mod compatibility |
| frontend/voip-stack-dashboard-card.js | привязка к общему engine, карточка контактов, текущий собеседник, исходящий popup |
| frontend/voip-stack-dashboard-card-editor.js | проверяемые настройки и визуальный редактор |
| frontend/voip-stack-dashboard-model.js | чистые вычисления, статус и идентичность абонентов, MDI/конфигурация/локализация |
| frontend/voip-stack-dashboard-view.js | DOM, стили, плитки и непрозрачный адаптивный popup |

Для всех операций с вызовом сохранять штатный engine (`voip-stack-engine.js`) и backend: не создавать параллельный PBX, дублирующий media session, вторую команду ответа или независимое состояние разговора.

## 3. Early Video — жизненный цикл

### 3.1 Browser → Browser (VP8)

- Вызов должен быть живым, прямым, адресованным конкретному browser endpoint, с актуальным pending offer. Привязка: call_id, generation, dial operation, source, target, runtime, browser document; не имя абонента.
- Клиент A может передавать только если он владелец вызова и текущий контролирующий документ, имеет разрешение передачи камеры и явный Early Video opt-in, а доступ к камере разрешён браузером. Не захватывать микрофон для preview. Receiver не включает собственную камеру.
- Использовать WebCodecs VP8; ориентир 640×360, до 30 fps (не обязательная производительность); с пакетной отправкой до 4 кадров без ожидания ACK между каждым кадром. Очередь и pending frame count ограничены.
- Browser B принимает, декодирует, рисует на доступных canvas. Общий receiver на один актуальный вызов/документ — не по receiver на card/popup. Поддержать одновременные виды, закрытие/повторное открытие popup, отдельные зеркала, visibilitychange и повторную загрузку после hidden arrival. Нет параллельных receive loops, один финальный stop.
- Считать согласие локальным и отзывным: `voip_stack_early_video_beta1_opt_in`. Не включать автоматически по существованию камеры.
- При Answer/Decline, отмене, истечении времени, смене звонка или владельца — немедленно прекратить захват, poll и показ; закрыть encoder/decoder, очистить таймеры и очередь. Ответ/отклонение отправляет штатный engine. Штатное видео/звук запускаются только своим нормальным жизненным циклом.

### 3.2 SIP → Browser (H.264)

- `direct_h264_offer(invite)`: authenticated_username, routing_target, source_host, отсутствие trunk/replaces/hold, remote_video_rtp_host == source_host, положительный RTP port, H264 packetization-mode=1, remote_can_send. Далее native_sip_source требует действующий SipLegDriver без client; авторизация получателя и актуального offer отдельно.
- Passive receive RTP до ответа, сборка H.264 access units через upstream RTP инструменты, передача Annex-B и корректный codec AVC по SPS/PPS. Ожидать IDR; клиент восстанавливает decoder при смене stream/codec. Не подменять pre-answer H.264 JPEG или FFmpeg. Не слать искусственный звук, keepalive, fast-update/проприетарные команды, не включать микрофон или камеру получателя.
- У узкого профиля YATE (User-Agent YATE/, без 100rel, eligible H.264 offer) последовательность: 100 Trying, 183 с recvonly SDP; через 6 секунд 180 с **тем же** SDP. Начальный bare 180 откладывается максимум 5 секунд (fallback, если preview не успел стартовать). Не посылать поздний bare 180 после уже объявленного SDP. Не переиспользовать таймер после смены диалога, answer/cancel/teardown. Остальные SIP-клиенты получают штатное сигнализирование. Этот набор нужен для проверенного устройства; не распространять на все SIP-клиенты без трассировки и теста.
- После ответа handoff на обычное native media; SDP recvonly до ответа сохранён. Полноценная обратная камера для конкретного SIP-терминала требует отдельного теста. Не менять штатную маршрутизацию, RTP security, auth.
- Не поддерживаются outgoing HA → внешний SIP pre-answer, группы/trunk/forwarded/replaces/held видео. Не пытаться обойти ограничения выбором произвольного RTP IP.

## 4. Контракт WS, приватность и ресурсы

Существующий совместимый идентификатор команды: `voip_stack/early_video_beta` (название историческое, не менять без миграции).
Поля: `op` = receive/ready/send/send_batch/stop, endpoint_id, document_id, call_id; stream_id, last_seq, timestamp (целое), keyframe, request_keyframe, frame (base64) или frames [{data,key,timestamp}]. Response: ready, codec, stream_id, frames, reset; H.264 добавляет диагностические поля. Точная схема в early_video_preview.py — источник истины.

Auth: require_websocket_authenticated, require_websocket_endpoint_control, browser_media_descriptor, live registered document, check recipient offered and source authorized. Чужой, устаревший или переставший быть controlling документ не может получать и передавать кадры либо остановить чужой поток. TTL 2 с, frame TTL 1.5 с; максимум 16 слотов, 24 кадра в очереди; base64 VP8 frame <= 131072, upload <= 4, response <= 12, очередь <= 524288 байт (native SIP <= 2097152, frame <= 524288). Не увеличивать лимиты без нагрузочных тестов. Нет доступа к камерному потоку по угадываемому URL или только знанию call_id. Не записывать видео, пароли, SIP capture, секреты или authSig в публичные логи.

Диагностика `window.__voipEarlyVideo` и alias `window.__voipEarlyVideoBeta`: версия, role (send/receive), status, codec, call, received/decoded/rendered/sent, fps, render_fps, bitrate_kbps, rtt_ms, gaps, skip/error, native SIP 183/status/RTP/access units/keyframes/decoder. Не смешивать с обычной статистикой `window.__voipStackEngine._video.stats`.

## 5. Интерфейс и особенности совместимости

- `type: custom:voip-stack-card`, mode: sip_account, device_id (реальный HA device ID, не SIP extension). Штатная карта сохраняет keypad, media settings, call status.
- Early Video виден на карте и/или popup; отображать canvas с сохранением пропорций. Высота ограничивается доступным viewport, Answer/Decline/Hang up и заголовок доступны без обрезания. Не наследовать прозрачность glass-темы на body popup; адаптировать к светлой/тёмной теме, размеры standard/large/fullscreen.
- Глобальный входящий popup — штатная привязка к аккаунту; исходящий popup для dashboard открывается при актуальном calling/ringing/in_call, автоматически закрывается при окончании, dismiss лишь сворачивает текущий popup. Повторный клик плитки открывает его снова. Не дублировать входящее окно. Состояние/идентичность звонка определяются из engine, не из имени плитки.
- `custom:voip-stack-dashboard-card` config: device_id, title, call_popup (default false), show_header_call (true), show_contacts (true), extensions_title (string), show_extension_count (true), icons (mapping extension/endpoint keys -> validated mdi:*). Иконки проверяются регулярным выражением, редактор выдаёт config-changed. Hang up относится только к реальному peer/call occurrence. Не заменять чужую кнопку Pick up опасным действием по совпадению имени. Скрытие Contacts не влияет на Extensions.
- Ringtone: при terminal state удалять заявки рингтона данной карточки/popup, остановить playback при отсутствии актуальных заявок, повторный lifecycle не создаёт дубли. Не глушить независимый актуальный звонок другого аккаунта. card-mod совместимость PhoneDialog: requestUpdate()/updateComplete shim для HTMLElement, без имитации полной Lit-модели.
- Destination: непустой upstream roster уважать; пустой — fallback по авторизованным доступным внутренним телефонам, исключать собственный/отключённые/недоступные. Парсить roster_json string/list/object contacts/entries. Последний вручную набранный цифровой номер сохранять только после принятого сервером исходящего запроса, отдельно для browser/account. Не сохранять URI с секретами, неуспешный и отменённый запрос. Версия frontend карты 1.0.4, dashboard 1.0.3.

## 6. Автоматизации и пробуждение

В upstream event.<phone>_call — EventEntity, state timestamp меняется на новый вызов/фазу, атрибут event_type классифицирует событие, account_direction рассчитывается для телефона. Не полагаться на sensor.call_state, если unavailable. Пример examples/tablet-wake.yaml включает экран при account_offered/ringing/answered входящего звонка, восстанавливает таймер по ended/missed/failed. Это конфигурационный пример, не универсальный драйвер экранов. Для конкретного планшета проверить имена событий, device control, доступность Wi-Fi, поведение при sleep/doze. При полной выгрузке браузера восстановление JS не гарантировано. При одновременных звонках добавить проверку активного call_id/состояния до возврата таймера. Не ослаблять экранные/сетевые/OS-защиты без согласия пользователя.

## 7. HACS / Marketplace и релизы

Репозиторий публичный, корневой `hacs.json` (name Lokio HA SIP, минимальная HA 2026.11.1, content_in_root=false, zip_release=false), полный программный комплект в `custom_components/voip_stack/`. Не менять домен `voip_stack`: он обеспечивает совместимость существующих config entries и сущностей. Локальная версия manifest.json — 1.0.6, GitHub Release — v1.0.6. Версия JS остаётся 1.0.4 / 1.0.3. При выпуске новой версии обновить manifest.json, VERSION сборщика и tag релиза согласованно. Не выдавать версию upstream за версию Lokio. Загрузки из двух репозиториев для одного домена запрещены: не удалять настройки существующей интеграции без резервной копии и отдельно проверенного плана миграции. Не заявлять, что HACS/Marketplace установка проверена без реального HA.

Сборщик проверяет точный upstream manifest до применения локального manifest и новых изображений brand; разрешает только указанные выше метаданные. Лицензии, зависимости и остальные файлы сохраняет.

## 8. Тестирование и Definition of Done

Из каталога репозитория (Python 3.10+ и Node.js с современными JS API):
```bash
for test in tests/test_*.py; do python "$test" || exit 1; done
for test in tests/*.cjs; do node "$test" || exit 1; done
```
Запускайте Python-файлы отдельными процессами: используются изолированные заглушки HA/runtime в sys.modules. Имеющиеся тесты: late180, preview, sip_preview (36 проверок); builder (4 проверки); pipeline, H264, visibility, shared receiver, dashboard, destination (6 Node-сценариев). Для проверок сборки используйте tests/test_builder.py. Эти тесты не заменяют реальный HA.

Ручная матрица:
1. A→B и B→A между браузерами: до ответа VP8 в card/popup, после — штатный звук/видео. При выключенной камере — обычный звонок, без предпросмотра.
2. Hikvision→A и →B по разным номерам: RTP/H264 до ответа, после — штатный звук/видео. Не завершать звонок самопроизвольно из-за старого таймера. Проверить устройство с другим User-Agent без задержки обычного 180.
3. Answer/Decline, cancel исходящим, обычный timeout; rингтон/preview завершаются в любой ветке, повторный вызов не наследует кадры/таймеры.
4. Вкладка hidden до вызова, затем visible, popup и карта одновременно, popup скрыть/открыть, сменить dashboard; не дублировать транспорты, видимые кадры возобновляются, терминальный cleanup.
5. Размеры телефонов/планшетов, glass/dark/light темы, оба popup, кнопки полностью доступны. Contacts/заголовки/иконки в редакторе и YAML.
6. Ручной набор неизвестного номера, успешный запрос, повторный набор зелёной кнопкой, перезагрузка, другой аккаунт, пустой roster, недоступные номера и ошибочный вызов.
7. Подмена endpoint/document/call/generation, чужой stop, истечение TTL, invalid/oversized frames не нарушают безопасность. Снимаем число активных слотов/таймеров до и после.
8. Планшет с погашенным экраном: проверить event в HA даже при недоступном sensor, switch/number работают независимо, popup появляется после пробуждения. Отсутствие связи не маскировать статусом Available.

Release checklist: тесты проходят; синтаксис Python/ESM корректен; README/ТЗ/примеры отражают реальные API; исходная MIT и сторонние уведомления присутствуют; нет приватных данных; полный ZIP собирается только из закреплённого upstream; провести контрольные живые звонки и отметить непроверенные сценарии. Не заявлять, что все модели SIP/Android поддержаны, если тестировалась лишь ограниченная конфигурация.


## Push-уведомления (1.0.6)

- Пер-аккаунт persisted поля в phone subentry: `push_enabled` (false по умолчанию), `push_notify_service` (точный зарегистрированный notify.mobile_app_*), `push_answer_page` (внутренний путь, по умолчанию /lovelace). UI: секция push_notifications в SIP account create/reconfigure. Не менять существующие идентификаторы.
- `ha/configuration/push_settings.py` валидирует путь/сервис. `ha/web/ha_bindings.py` добавляет durable receiver только при opt-in и доступном notify service, использует существующий popup_pending маршрут. Service registration/removal пересчитывают доступность; штатный popup должен быть настроен на этом клиенте.
- `ha/companion/push_notifications.py`: entry-owned lifecycle, только canonical account_offered и живой pending browser offer, дедупликация по Dial и endpoint, случайный уникальный tag/action, URI на стандартный HA route, никаких изменений RTP/early video и никакого фонового SIP answer.
- Decline: аутентифицированный HA user из контекста события mobile_app_notification_action; проверка control permission, повторная проверка текущего session/dial/offer и конфигурации, scope на endpoint, существующая команда RouteChoice decline, не трогать другие аккаунты. Не доверять входящим call_id/endpoint_id или принимать старые токены. При окончании/ответе/перенаправлении/выключении или unload отправить clear_notification; сетевой сбой локализовать, не прерывать звонок.
- `tests/test_push_notifications.py`: isolated tests lifecycle/dedup/URI/decline/stale/authorization. Проверка на реальных Android/iOS и работающем HA обязательна до стабильного релиза.
