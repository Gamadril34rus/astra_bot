# ASTRA BOT — архитектура и режим эксплуатации (память Z AI)

Обновлено: 2026-12-31 (Z AI). Источник истины — код репозитория; этот файл
фиксирует **установленную** архитектуру, чтобы каждый новый запуск Z AI не
повторял исследование (ТЗ §2, §18).

## 1. Где работает бот

- Единственный рабочий экземпляр — **GitHub Actions** в `Gamadril34rus/astra_bot`,
  ветка `master`. Отдельного сервера нет; Render/Docker-файлы в репо — legacy.
- Торговый тик: workflow `.github/workflows/zeus-live-clock.yml` →
  `scripts/zeus_live_clock.py` (функция `one_tick`), расписание ~каждые 10 минут.
  BingX **VST (демо-счёт)**: `ZEUS_VST=1`, `ZEUS_MAINNET=0` — проверяется в
  отдельном шаге перед запуском, иначе тик прерывается.
- Состояние — файлы в `models/` (JSON/JSONL), коммитятся в `master` после
  каждого тика («live: commands/entries/positions state (auto)»). Белый список
  сохранения — переменная `SAVE_LIST` в workflow. Новый state-файл, который
  должен пережить тик, нужно добавить туда же.
- Репозиторий публичный, история ~3.8 ГБ → **не клонировать целиком**. Для
  чтения — GitHub REST API; для правок — Contents/Git Data API (скрипт
  `scripts/zai_commit_file.py`) или разреженный clone
  `git clone --depth 1 --filter=blob:none --sparse` + `sparse-checkout set astra_bot tests config scripts`.
- Секреты (BingX ключи, Telegram) — только в Secrets репозитория; Z AI их не
  видит и не должен запрашивать. Голос Z AI в Telegram — через
  `workflow_dispatch` workflow `zai-report.yml` (вход `text`), без токена.
- CI: `Quality gates (TZ §35)` (pytest, ruff для изменённых файлов, import smoke,
  лимит роста state) и `Market-aware smoke` запускаются на каждый push в master.

## 2. Торговый контур (что реально торгует)

- Стратегия: **`momentum_pulse`** (`astra_bot/strategies/momentum_pulse.py`):
  режим 4h (EMA21 vs EMA55 + ADX14 ≥ `PULSE_ADX_MIN`=25) → пробой 1h закрытием
  за max/min последних `PULSE_BREAKOUT_BARS`=12 баров, RSI ≥ 62 (long) /
  ≤ 38 (short), cap volume_ratio ≤ 3. Стоп = max(2×ATR14(1h), 1% цены),
  тейк плана 2.5R (далее зажимается exit-планом в 2.0–2.3R).
  `zeus_channel_boundary` и `zeus_multi_top_breakdown` **выведены** из live-пути
  16.12.2026 (их история в журнале до 15.12 — не смешивать с текущей стратегией).
- Универсум: `FEED_SYMBOLS` в `astra_bot/decision/live_arm_feed.py` — 20 самых
  ликвидных USDT-M perpetuals; с 31.12 `feed_symbols()` = база + «недавние
  листинги» из `models/zeus_symbol_profiles.json` (universe=true) минус
  заблокированные.
- Профили символов (`astra_bot/decision/symbol_profiles.py`, файл
  `models/zeus_symbol_profiles.json`, пишет только daily-скан/Z AI, тик читает):
  `blocked` (временно без входов, `until`), `trail_only` (без TP1 и runner TP —
  только BE + ATR-trail; все 5 «лечений TP» в zeus_live_clock пропускают план),
  `universe=true`, `risk_scale` ≤ 1. Авто-guard убыточных: ≥ 6 закрытых сделок за
  14 дней с ΣR ≤ −3 → блок на 7 дней после последнего выхода (env
  `ZEUS_SYMBOL_AUTOBLOCK_*`, 0 = выкл). Гейт `symbol_blocked` в `run_arm_entries`.
- Листинги: `scripts/zai_listing_scan.py` (daily, публичные endpoint'ы BingX:
  `launchTime`, объём, спред): новые за 24 ч — только информация (стратегии нужно
  ≥ 60 закрытых 4h-баров ≈ 14 дней); 14–45 дней с объёмом ≥ $8M и спредом ≤ 0.3%
  — до 2 самых ликвидных получают trail_only + universe + риск ×0.5; после 45
  дней — обычный профиль.
- Путь ордера: `produce_pending` (candidates → `models/zeus_arm_pending.jsonl`)
  → `live_arm_wiring.run_arm_entries` (гейты: fresh, conf ≥ 0.55, стоп ≥ 1%,
  HTF-bias, символ уже открыт, `max_entries`=`ZEUS_MAX_ENTRIES_PER_TICK`=1,
  1 вход на сторону за тик, same-side cluster ≤ 4, cooldown'ы, margin M2–M4,
  клип notional до `max_position_value_usdt`) → `LiveBroker.open_with_protection`
  ( маркет + стоп + TP1 30% @1.2R + runner TP 70% @2.0R).
- Плечо: `ZEUS_LIVE_FORCE_LEVERAGE=50`, но `liq_safe_leverage` ограничивает так,
  чтобы ликвидация была за стопом (стоп 2% → ≤39x, 4% → ≤21x). Риск на сделку —
  от equity × лестница confidence × `ZEUS_RISK_SCALE`=0.6.
- Выход: `astra_bot/decision/live_exit_engine.py` (режим `on`, политика `atr`):
  иерархия liquidation > hard stop > план; BE при MFE ≥ 0.75R (`ZEUS_BE_TRIGGER_R`),
  ATR-trail k=3 (`ZEUS_LIVE_TRAIL_K`), MAE-cut 0.95R, max hold 48h,
  структурный стоп D1; ratchet и VOL_EXPANSION выключены (`ZEUS_RATCHET_APPLY=0`,
  `ZEUS_VOL_EXP_MODE=off`). Все параметры — env в workflow, код хранит
  «безопасные» значения по умолчанию.
- CHANMAX (Z AI 02.01, `astra_bot/decision/chanmax_shadow.py`): высота канала
  2×H90(регрессия 96 закрытых 1h-баров)/цена против стопа. Аномально широкий
  канал (> `ZEUS_CHANMAX_RATIO`=4×стопа) = всплеск волатильности, пробой
  выдыхается (2.6y: худший квинтиль, −0.006R/сделку; пропуск → PF 1.28→1.32).
  Режим `ZEUS_CHANMAX_MODE`: **shadow** (по умолчанию: только запись
  `chanmax_shadow` в журнал, вход проходит), `live` (arm_skip reason=chanmax),
  `off`. Feed (`live_arm_feed.scan_symbol`) прикладывает `chan_proj` к строке,
  wiring (`run_arm_entries`) читает и логирует; digest считает попадания по
  символам (`gates_24h.chanmax_shadow`). Модуль чистый, fail-open.
- Защита счёта: day-loss gate 5% (UTC-день), kill-switch PF-окно
  (`ZEUS_KILL_PF_WINDOW=20`), `zeus_heat`, stop-out cooldown 4h, а с 31.12 —
  `ZEUS_REENTRY_COOLDOWN_H=12` (после любого закрытия) и
  `ZEUS_SAME_SIDE_GAP_MIN=60` (между same-side входами по разным символам).
- Комиссии BingX: ~0.05%/сторона (taker), измеренные $31/сделку при notional
  ~$50k. В R: fee/R ≈ 0.1% / стоп%. Это 40–50% всего убытка — главный
  структурный дрейф.

## 3. Данные и где что искать

| Файл | Содержимое |
|---|---|
| `models/zeus_live_trades.jsonl` | входы (`event=entry`: fill, stop, tp, qty, lev, slip) и выходы (`event=exit` с `r_multiple`, `mfe_r`, `fees`, `funding_fee`, `tp1_leg`, `runner_leg`, `scratched`). Записи `exit_reason="income"` без `r_multiple` — доходная история, не сделки |
| `models/zeus_live_journal.jsonl` | журнал тика: `pending_signal`, `arm_skip`, `STOP_UPDATE`, `exit_shadow`, `regime_tick`… (ротация при 50 МБ) |
| `models/zeus_live_positions.json` | `{"positions": {"SYM|side": plan}}` — открытые планы, `be_moved`, `peak_*`, `initial_stop` |
| `models/zeus_live_stop_log.jsonl` | история перемещений стопа |
| `models/zeus_vol_cooldowns.json` + `zeus_vol_cooldown_events.jsonl` | cooldown'ы symbol\|side (STOP_OUT 4h, EXIT_COOLDOWN 12h, VOL_EXPANSION 30m) |
| `models/zeus_side_gap.json` | время последнего входа по каждой стороне (гейт 60 мин) |
| `models/zeus_live_entries.jsonl` | все попытки входа, включая отказы биржи (`error_msg`) |
| `models/zeus_symbol_profiles.json` | профили символов: blocked / trail_only / universe / risk_scale |
| `models/zai_listing_scan.json` | итог ежедневного скана листингов BingX |
| `models/zai_digest_daily.json` | ежедневный digest для Z AI (05:00 МСК) |
| `docs/ZAI_STATE.md` | память Z AI: решения, backlog, расписание, учёт запусков |

## 4. Ежедневный контур аудита (с 31.12)

1. 05:00 МСК — `astra-daily-health`: `daily_health_check.py` (тревоги) →
   `zai_daily_digest.py` (факты) → коммит digest → script-часть отчёта в Telegram.
2. 05:05 МСК — Z AI (cron): читает digest + сырые данные через API, анализирует,
   принимает решения, правит код при необходимости (тесты → деплой → проверка
   тика), дополняет `docs/ZAI_STATE.md`, отправляет решения в Telegram через
   `zai-report.yml`.
3. 14:00 и 21:00 МСК — короткие проверки Z AI (деградация, ошибки, новые
   листинги). Внеочередной запуск — по тревоге из digest или сообщению владельца.

Ограничение бесплатного тарифа: точный остаток квоты Z AI недоступен через API,
поэтому расписание консервативно (3 запуска/сутки) и учёт ведётся в
`docs/ZAI_STATE.md` (§5). GitHub Actions не может вызвать Z AI сам — его
вызывает планировщик Z AI (cron), GitHub только готовит данные.

## 5. Правила изменений (из ТЗ)

- Сначала измерить (журнал/бэктест), потом минимальный патч, тесты, деплой,
  проверка тика; откат — env в workflow или revert коммита.
- Не отключать защиты, не менять риск вверх без данных, не мартингейл,
  не вывод средств, не трогать secrets.
- Каждое изменение — запись в `docs/ZAI_STATE.md` с датой, причиной, метрикой
  для проверки и способом отката.
