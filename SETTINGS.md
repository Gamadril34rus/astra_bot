# SETTINGS — канон live/paper Zeus

Дата среза: **19.12.2026 (astra_flow v6)**. Этот файл описывает именно Zeus. Не использовать его как замену общему конфигу проекта и наоборот. См. [карту конфигурации](docs/CONFIGURATION_MAP.md).

**Не менять риск, плечо, exit-engine, флаги окружения и стоп-краны без прямого слова владельца.** Источник чисел — отмеченный код или workflow. Столбец «Live workflow» показывает значение в `.github/workflows/zeus-live-clock.yml`, а не обещает, что секреты владельца имеют определённые значения.

## Канонические параметры Zeus

| Параметр | Источник | Default в коде | Фактически в live workflow |
|---|---|---:|---:|
| Live-стратегия | `live_arm_feed.py` → `momentum_pulse.detect_pulse` | ASTRA-Pulse: 4h EMA21/55+ADX режим, 1h пробой 12 баров + RSI (объёмный гейт снят в v3.1: PULSE_VOL_MULT=0) | Единственный источник live-входов; channel/multi-top и TU-кандидаты ушли из order path |
| Универсум | `live_arm_feed.py FEED_SYMBOLS` | v5 (astra_flow v4, 18.12): BTC, ETH, SOL, BNB, XRP, DOGE, LINK, AVAX, ZEC, HYPE, 1000PEPE, LTC, ENA, WLD, NEAR, TAO, AAVE, STRK, SUI, ADA — топ-20 по 24h quote-объёму (USDT-M) | v5 (20 пар; диагноз засухи 17–18.12: 8 мажоров дали 0 сигналов за 36h, валидные сетапы были только вне фида; 45d контроль: 20 пар ≈6.3 входа/день PF 1.34 против ≈3.9/день PF 1.21 на 8 парах) |
| Confidence risk ladder | `live_arm.py`, `conf_risk_ladder.py` | confidence ≥0.88 → 2.2%; ≥0.80 → 1.7%; ≥0.70 → 1.3%; ниже — fallback 1% | Та же лестница; применяется только при разрешённом arm-входе |
| MAX_OPEN | `live_arm.py` | 5 | 5 (кодовое ограничение) |
| SAME_SIDE_SOFT_CAP | `live_arm.py` | 3; дополнительный hard cluster cap = 4 | 3 / 4 |
| Cooldown входа | `live_arm.py` | 20 минут на strategy / symbol / side | 20 минут |
| FRESH_MAX_SEC | `live_arm_wiring.py` | 2700 секунд (45 минут) | 2700 секунд |
| Дневной / недельный убыток | `live_risk.py` | 4% / 6% от equity | VST experiment: автоматический day/week HALT отключён; ручная блокировка и защита позиций остаются |
| Kill PF threshold | `live_risk.py` | HALT при n ≥ 5 и PF < 1 | VST experiment: PF auto-HALT отключён; аудит считает уникальные финальные выходы |
| ZEUS_KILL_PF_WINDOW | `live_risk.py` + live workflow | 0 / пусто = cumulative | 20 последних подходящих exits после reset/epoch |
| MAX_LEVERAGE | `LiveBrokerConfig` | 10 | astra_flow v7 (20.12): `ZEUS_LIVE_MAX_LEVERAGE=50` (потолок кода поднят 10 → 50, env-дефолт fail-safe 10) |
| Default leverage | `LiveBrokerConfig`, candidate | 5 до расчёта / override | v7: входы принудительно `ZEUS_LIVE_FORCE_LEVERAGE=50` + liq-safety клэмп |
| Leverage ladder | `live_arm.py` | confidence/EV ступени 10/5/3 с ограничением max | v7: верхний лимит 50; force 50; `liq_safe_leverage` (live_arm.py) обязана держать ликвидацию ЗА стопом: плечо сделки = min(50, 1/(d+0.5%)−1), d = дистанция стопа → d=1% → 50x, d=1.75% (медиана live) → 43x, d=2% → 39x, d=4% → 21x. Риск/кол-во не меняются — плечо двигает только маржу и цену ликвидации |
| Take RR clamp | `exit_plan.py` | [2.0; 2.3]R | [2.0; 2.3]R |
| TP quantity fractions | `exit_plan.py` `PLAN_TP_FRACTIONS` | 30% / 70% | 30% / 70% (v6: TP1-нога 30% @ 1.2R, раннер 70% @ 2.0R) |
| Runner TP (v6) | `runner_tp_v1.py` (вызов из `live_arm_wiring.py` после open_with_protection), env `ZEUS_RUNNER_TP_RR` | не задан (off) | astra_flow v6 (19.12): `2.0` — сразу после входа ставится TAKE_PROFIT-нога closePosition на остаток позиции на 2.0R (TP1-нога 30% на 1.2R срабатывает раньше по пути); отклонение нефейтально — раннер падает на трейл-профиль. Легаси-heal 1.5R вакцинирован (`runner_tp_healed_v1`) |
| Entry cooldown после VOL_EXPANSION | `reentry_guard.py` | 1800 секунд (30 минут) | 30 минут |
| Exit-engine | `live_exit_engine.py` | `shadow` | `ZEUS_LIVE_EXIT_ENGINE=on` |
| Trail policy | `live_exit_engine.py` | `atr` | `ZEUS_LIVE_TRAIL_POLICY=atr` |
| ATR trailing | `live_exit_engine.py`, `exit_plan.py` | 2 × ATR(14), 4h с fallback на 1h; k env-ручка `ZEUS_LIVE_TRAIL_K` (default 2.0) | astra_flow v5 (18.12): `k=3` — трейл шире, раннеры дышат (faithful-сим 2.6 лет: +0.04 PF против k=2) |
| MAE_CUT | `live_exit_engine.py`, `exit_plan.py` | 0.9R; leverage trigger scale 0.75; EFFECTIVE-override `ZEUS_LIVE_MAE_CUT_R` | astra_flow v5 (18.12): `0.95` (эффективный порог; v4 0.675 стоил ~0.09 PF — 1h-пробои ныряют на −0.7R и восстанавливаются) |
| MAX_HOLD | `live_exit_engine.py` `live_max_hold_seconds` + env `ZEUS_LIVE_MAX_HOLD_H` (default 9, диапазон 1..168) | astra_flow v5 (18.12): **48h**. Ключевая находка faithful-сима 2.6 лет (20 пар, комиссии, капы 5/3): 9h-потолок срезал −127R (+145R против +18R при TP 2.0R) — импульс 1h-пробоя раскрывается 20–30h, а 9h-выход фиксировал в среднем +0.27R. Откат = убрать env-строку (код-дефолт остался 9h) |
| VOL_EXPANSION | `exit_plan.py` / exit manager / `live_exit_engine.py` env `ZEUS_VOL_EXP_MODE` | ratio 2.0 (full) | astra_flow v6 (19.12): `off` — правило унаследовано от channel-эры и никогда не было в валидационном симе; в live давало 59% всех выходов (чёрн WLD 19.12: 5 входов за 4h, 4 скретча на комиссиях), live-стек без него: PF 0.71→1.08 на 2.6г симе. Значения: `full` (легаси) / `adverse` (только бар против позиции) / `off` |
| Ratchet step-locks | `live_exit_engine.py` env `ZEUS_RATCHET_APPLY` (гейт внутри `ratchet_e_stop_candidate` — покрывает engine apply, shadow и heal-путь разом); плотность ступеней env `ZEUS_RATCHET_STEP` (0.5 легаси / 0.25 плотнее) | применяется после BE | astra_flow v6 (19.12): `0` — полностью выкл (кандидат всегда None); ratchet — live-only правило, которого не было в валидации; на 2.6г симе одно оно резало PF 1.08→0.97 (avgW 1.54R→0.81R, BE-чёрн ×2) |
| D1 structural tighten | `exit_plan.py` | buffer_pct 0.003; только подтягивание | 0.003; только подтягивание |
| Zone shadow | `zone_shadow.py` | `ZONE_SHADOW=0` (выключен) | `ZONE_SHADOW=1` |
| Zone entry veto | `live_arm_feed.py` | `ZONE_TRADE_FILTER=0` (выключен) | astra_flow v3 (18.12): `0` — вето зоны снято с order path по бэктесту 2.6 лет (срезает матожидание ~2.7×: +88R PF 1.09 без него против +33R PF 1.05 с ним); теневой профиль `ZONE_SHADOW=1` продолжает наблюдение, поток решений по-прежнему пишется в `models/zone_trade_filter.jsonl` |
| Session profile | `live_session.py` | `ZEUS_SESSION_PROFILE=0` (выключен) | `0` (astra_flow v2: пресеты настроены на ушедшую channel-стратегию; BE/TP1 управляются статикой) |
| Session BE / TP1 (static) | `live_session.py` | BE 0.9R / TP1 1.2R при выключенном профиле (astra_flow v2) | `ZEUS_BE_TRIGGER_R=0.9` (без изменений); `ZEUS_TP1_RR=1.2` (astra_flow v6: ранний 30%-скалаут на 1.2R возвращён + раннер 70% на `ZEUS_RUNNER_TP_RR=2.0` — WR 32→39.5% при PF 1.055, DD −81R→−50R на 2.6г faithful-симе v6) |
| Runner-TP heal (legacy) | `zeus_live_clock.py` heal_ratchet_and_runner_tp; `live_positions.load_positions` | 1.5R runner TP при n_tp=0 и флагах early/be_moved | astra_flow v5.1 (18.12): в v5-режиме (`ZEUS_TP1_RR≥2.0`) heal выведен из игры — `load_positions` помечает каждый план `runner_tp_healed_v1=True` (анти-кэп: из-за eventual consistency get_open_orders heal ставил TAKE_PROFIT 1.5R всем объёмом уже на первом тике нового входа, кейс WLD 18.12 22:02 МСК); легаси-режим (<2.0) — байт-в-байт прежний |
| ZEUS_PF_SKIP_SCRATCHED | `live_risk.py` | 1 (игнорировать scratched exits) | 1 |
| PF accounting | `live_risk.py` | Один финальный exit на trade_id; partial_fill отдельно не учитывается | Один финальный exit на trade_id; повторные exit обновляются последней записью |
| ZEUS_STOP_PULL_PCT | `live_exit_engine.py` | 0 (выключен) | 0 |
| ZEUS_RETEST_V1 | `zeus-live-clock.yml` | Shadow-режим задаётся кодовым/runner default | `shadow` |
| ZEUS_MIN_STOP_PCT | `live_arm_wiring.py` | 0.01 | 0.01 |
| ZEUS_DEAD_FLAT_EXIT | `zeus_live_clock.py` | 1 (включён); age=12h, MFE=0.15R | astra_flow v5 (18.12): `1; age=49h, MFE=0.15R` — backstop остаётся выше MAX_HOLD 48h (как в v4 над 9h: никогда не стреляет раньше потолка), чтобы не резать раннеры на 12h |
| TU DEMO-кандидаты | `tu_demo_feed.py` | `TU_DEMO_ENABLED=0` | `0` (astra_flow v2: TU-опрос удалён из live-tick; momentum_pulse — единственный источник входов) |
| PULSE-параметры стратегии | `momentum_pulse.py` | ADX_MIN 18 / ADX_STRONG 25; BREAKOUT_BARS 12; VOL_MULT 1.3 (boost ≥1.6); RSI 55/45; ATR_MULT 2.0; MIN_STOP_PCT 0.01; TP_RR 2.5; BASE_CONF 0.90 (+0.05 +0.05, кэп 0.97) | astra_flow v3 (18.12): `PULSE_ADX_MIN=20`, `PULSE_RSI_LONG_MIN=62`, `PULSE_RSI_SHORT_MAX=38` — тюнинг качества сигнала по бэктесту 2.6 лет (BingX 1h/4h, 8 пар, полная live-лестница выходов); astra_flow v3.1 (18.12): `PULSE_VOL_MULT=0` — объёмный гейт снят: parity-аудит нашёл, что валидационный движок никогда не применял фильтр объёма (свечи экспонировали `.v`, стратегия читает `volume`), а при честно включённом гейте он срезает матожидание (2.85/д PF 1.08 +61.7R против валидированных 3.57/д PF 1.09 +87.9R; 2025: +45R против +25R, 2026: +35R против +18R); пробой+RSI 62/38 — самодостаточное подтверждение; **astra_flow v5 (18.12):** `PULSE_ADX_MIN=25` — faithful-сим 2.6 лет (20 пар, комиссии 0.05%/сторона, внутрибаровый MAE, капы 5/3): PF 1.11→1.16, по годам 1.20/1.13/1.15, ритм 2.6 входа/день, 0 дней без входов на 779 |

### Как читать сессионные значения

С **astra_flow v2 (15.12)** в live workflow установлено `ZEUS_SESSION_PROFILE=0`: сессионные пресеты были настроены на ушедшую channel-стратегию и выключены. Действующие значения BE/TP1 — статические `ZEUS_BE_TRIGGER_R=0.9` и `ZEUS_TP1_RR=1.2` (шире первая цель и позже безубыток: momentum-пробоям нужен простор для отката). Профиль сессии можно вернуть отдельным словом владельца; тогда его пресеты снова начнут переопределять статику (кроме случая `ZEUS_SESSION_LOCK_ENV=1`).

| Профиль | Будни, МСК | Выходные, МСК | BE trigger | TP1 RR | Новые входы |
|---|---|---|---:|---:|---|
| fat | 10–12, 16–20 | не применяется | 0.50R | 0.70 | да |
| normal | 03–06, 13–15, 21–22 | 16–19 | 0.40R | 0.55 | да |
| thin | 00–02, 23 | 10–12, 15, 20–21 | 0.30R | 0.45 | да |
| off | 07–09 | остальные часы | 0.30R | 0.45 | нет; открытые позиции сопровождаются |

Источники: `astra_bot/decision/live_session.py`, `ZEUS_SESSION_PROFILE=0` в live workflow (astra_flow v2).

## Live workflow и secrets

Фактические значения из `.github/workflows/zeus-live-clock.yml`:

| Имя | Откуда поступает | В workflow |
|---|---|---|
| `ENVIRONMENT` | YAML | `live` |
| `ZEUS_LIVE` | GitHub Actions Secret | Проверяется guard; без значения `1` live-адаптер не запускается |
| `ZEUS_VST`, `ZEUS_MAINNET` | YAML | Жёстко VST-only: `1` / `0`; mainnet не берётся из Secrets |
| `ZEUS_ARM` | GitHub Actions Secret | Разрешение новых arm-входов |
| `BINGX_API_KEY`, `BINGX_API_SECRET` | GitHub Actions Secrets | Передаются в процесс; не печатать и не сохранять в git |
| `TELEGRAM_LIVE_BOT_TOKEN`, `TELEGRAM_ADMIN_ID`, `TELEGRAM_CHAT_ID` | GitHub Actions Secrets | Telegram-команды и уведомления |
| `TG_TEST` | GitHub Actions Secret | Передаётся live clock |
| `ZEUS_RETEST_V1`, `ZONE_SHADOW`, `ZONE_TRADE_FILTER` | YAML | `shadow`, `1`, `0` (astra_flow v3: зона-вето снято, тень осталась) |
| `ZEUS_LIVE_FORCE_LEVERAGE`, `ZEUS_LIVE_MAX_LEVERAGE` | YAML | v7 (20.12): `50`, `50` (клэмп liq_safe_leverage в коде; даунгрейд 50→25→10→5 если символ режет плечо) |
| `ZEUS_KILL_PF_WINDOW` | YAML | `20` |
| `ZEUS_LIVE_EXIT_ENGINE`, `ZEUS_LIVE_TRAIL_POLICY` | YAML | `on`, `atr` |
| `ZEUS_BE_TRIGGER_R`, `ZEUS_SESSION_PROFILE`, `ZEUS_TP1_RR`, `ZEUS_RUNNER_TP_RR` | YAML | `0.9`, `0`, `1.2`, `2.0` (astra_flow v6: TP1-нога 30% @ 1.2R + раннер-TP 70% @ 2.0R ставятся при открытии входа) |
| `ZEUS_VOL_EXP_MODE`, `ZEUS_RATCHET_APPLY` | YAML | `off`, `0` (astra_flow v6: выходы только по валидированной лестнице — трейл k3/D1/MAE 0.95R/hold 48h/BE 0.9R; ratchet — shadow-only) |
| `ZEUS_VST_DISABLE_PERFORMANCE_HALT` | YAML | `1` (только при подтверждённом VST endpoint) |
| `ZEUS_STOP_PULL_PCT` | YAML | `0` |
| `ZEUS_PF_SKIP_SCRATCHED` | YAML | `1` |
| `ZEUS_MIN_STOP_PCT` | YAML | `0.01` |
| `ZEUS_DEAD_FLAT_EXIT`, `ZEUS_DEAD_FLAT_AGE_H`, `ZEUS_DEAD_FLAT_MFE` | YAML | `1`, `49`, `0.15` (astra_flow v5: age выше 48h-потолка — чистый backstop; было `12`) |
| `PULSE_ADX_MIN`, `PULSE_RSI_LONG_MIN`, `PULSE_RSI_SHORT_MAX`, `PULSE_VOL_MULT` | YAML | `25`, `62`, `38`, `0` (astra_flow v5: ADX-гейт 20→25; RSI 62/38 и VOL_MULT=0 — с v3/v3.1) |
| `ZEUS_LIVE_MAX_HOLD_H`, `ZEUS_LIVE_TRAIL_K`, `ZEUS_LIVE_MAE_CUT_R` | YAML | `48`, `3.0`, `0.95` (astra_flow v5: лестница выходов по faithful-симу 2.6 лет; код-дефолты сохраняют v4: 9h / 2.0 / 0.675-эфф.) |
| `PULSE_TP_RR` | YAML (не задан) | не задан — код-дефолт 2.5, exchange-TP клэмпится в [2.0; 2.3]R |

Секреты владельца не раскрываются этим документом. Значение Secret нельзя вывести из имени переменной или из пустого/непустого поля YAML. VST и mainnet больше не выбираются секретами: live workflow принудительно задаёт VST=1 / MAINNET=0.

## Общая конфигурация проекта — НЕ Zeus

`config/settings.yaml` — общий конфиг ASTRA BOT. В нём есть `risk_per_trade=0.004` (0.4%), `daily_loss_limit=0.02` (2%) и `weekly_loss_limit=0.04` (4%). **Эти значения не заменяют Zeus-канон 4% дневного / 6% недельного ограничения, Zeus risk ladder и Zeus-параметры.** Не копировать значения в обе стороны. Бумажный Zeus отдельно описан в `config/paper_zeus_clock.yaml`.

## VST experimental mode

В live workflow принудительно заданы ZEUS_VST=1 и ZEUS_MAINNET=0. ZEUS_VST_DISABLE_PERFORMANCE_HALT=1 отключает только автоматические дневной/недельный/PF HALT, и только когда сам созданный клиент подтверждает VST endpoint. Риск на сделку, плечо, MAX_OPEN, same-side/cluster caps, margin gates, ручная блокировка входов, ручной kill-switch и сопровождение/защита открытых позиций не отключаются. На mainnet этот override не действует. Старый файл PF HALT не удаляется и не сбрасывается; в VST он игнорируется только в этом явно разрешённом режиме.

PF и дневной/недельный PnL теперь считают только финальные event=exit строки. partial_fill не добавляется вторым разом: итоговый exit уже агрегирует realized PnL позиции. Повторные exit для одного trade_id схлопываются до последней записи.

## Операционные запреты

- ON/режим exit-engine, изменения риска на сделку, ENV вне фиксированного VST-профиля, Disable/Enable workflows и любые действия с real — только прямое слово владельца.
- Не править `models/` вручную ради документации.
- Force-push и отключение Gitleaks запрещены.
