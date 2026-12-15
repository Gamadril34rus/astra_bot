# TU Indicator Reconstruction — итоговый отчёт (2026-12-11)

Ветка: `research/tu-reconstruction-finish-20261211` (создана от
`fix/tu-public-api-vst-20261211`, PR #476). Ничего не мержится, master не
трогается, торговый контур не меняется.

---

## 1. Аудит текущей реализации

### Места, зависящие от недокументированного TU endpoint / polling / формата ответа

| Файл | Зависимость | Характер |
|---|---|---|
| `astra_bot/decision/tu_public_api.py` | Прямое обращение к недокументированному informer-endpoint `quotes.tradersunion.com/api/v3/informer/technical-analysis/detailed/` | Предполагаемый формат: `status/code/data/ticker_id/m30/h1/{ma,ta,indicators[]}`; жёсткие `ticker_id` и слаги 5 символов; 12 MA + 13 TA голосов |
| `scripts/poll_tu_signals.py` | Polling поверх `tu_public_api` | Пишет `models/tu_signal_{latest,state,journal,poll_status}`; журнал наследует формат снапшота |
| `.github/workflows/zeus-live-clock.yml` | Запускает poller как bounded best-effort шаг VST live-clock | Единственное место, где автоматизированный сбор TU реально выполняется |
| `astra_bot/decision/tu_signal_source.py` | Playwright DOM-poller страниц TU (заблокирован Cloudflare с 2026-11-29) | Зависит от DOM-селекторов виджета TU; в poller-пути более не используется, но модуль и тесты остались |
| `astra_bot/decision/tu_demo_feed.py` | Потребляет файл `models/tu_signal_latest.json` (продукт poller) | Зависимость только от формата файла, не от сети; env-гейт `TU_DEMO_ENABLED=1`+`ZEUS_VST=1`+`ZEUS_MAINNET=0` |
| `docs/TU_SIGNAL_INTEGRATION.md` | Документирует endpoint и его недокументированность | — |

`tu_signal_consensus.py`, `tu_indicator_reconstruction.py`,
`tu_indicator_history.py` сетевых зависимостей от TU не имеют (чистая математика).

### Что сохранить (без изменений)

- **`astra_bot/research/tu_indicator_reconstruction.py`** — ядро реконструкции:
  27 расчётов, TU-панельная проекция, сравнение и агрегация снимков. Никаких
  сетевых вызовов; статусы честно размечены Unverified/InsufficientData;
  `status_calibrated=False`, `entry_eligible=False` на каждом выходе.
- **`astra_bot/research/tu_indicator_history.py`** — векторизованная per-bar
  история тех же 27 расчётов; каузальность подтверждена тестом.
- **`astra_bot/decision/tu_signal_consensus.py`** — чистая математика голосов
  (fail-closed, строгая доля ≥0.62, одинаковые направления 30m/1h).
- **Новые модули этого PR**: калибровочный стенд и replay (см. раздел 3).

### Что отключить или удалить (решение владельца)

- **Автоматизированный шаг TU-polling в `zeus-live-clock.yml`** — по текущему
  директивному запрету (не использовать автоматизированный сбор данных с
  сайта TU) его следует отключить, пока владелец явно не подтвердит
  использование недокументированного public-informer endpoint. Код poller
  изолирован и fail-closed: отключение не ломает live-clock (шаг и так
  `continue-on-error`).
- **`astra_bot/decision/tu_signal_source.py`** (Playwright-путь) — устарел:
  Cloudflare-блок, заменён informer-путём, нигде не вызывается. Кандидат на
  удаление вместе с `tests/test_tu_signal_source.py` и
  `requirements-tu.txt`; решение за владельцем.

### Что переиспользовать

- `tu_demo_feed.py` — логика кандидата (свежесть снапшота ≤15 мин,
  ATR-стоп ≥1.4×ATR/1%, swing-12+буфер, таргет 2R, net RR ≥1.7 после
  комиссий 0.10%+slippage 0.05%) пригодна для любого одобренного источника
  TU-подобных голосов.
- `tu_public_api.py` — изолированный read-only адаптер; держать как
  референс формата, фактическое использование — только по слову владельца.
- Панельная проекция `build_tu_panel` — отправная точка для калибровки
  статусов через стенд.

### Тесты, которые должны оставаться зелёными

83 теста (все зелёные локально, Python 3.12.16, pytest 9.0.2):

- `tests/test_tu_indicator_history.py` (7)
- `tests/test_tu_signal_consensus.py` (6)
- `tests/test_tu_signal_source.py` (10, параметризация) — до решения об удалении модуля
- `tests/unit/test_tu_public_api.py` (6)
- `tests/unit/test_tu_demo_feed.py` (11)
- `tests/unit/test_poll_tu_signals_api.py` (2)
- `tests/test_live_clock_structure.py` (6)
- `tests/test_live_arm_wiring.py` (12)
- `tests/test_live_clock_workflow_resilience.py` (3)
- `tests/research/test_tu_calibration_stand.py` (11) — новые
- `tests/research/test_tu_replay.py` (9) — новые

---

## 2. Матрица 13 индикаторов + 12 MA

Легенда статусов: **VERIFIED** — формула и правила подтверждены TU;
**PARTIALLY VERIFIED** — часть правил подтверждена публичными наблюдениями
панели TU, формула значений не подтверждена; **UNVERIFIED** — инвентарь
строки подтверждён (13 типов приходят из TU informer inventory), но ни
формула, ни периоды, ни правила статусов не подтверждены. Стандартные
формулы TradingView сознательно НЕ выдаются за формулы TU.

### Технические индикаторы

| # | Индикатор (параметры в коде) | Формула в коде | Подтв. документацией TU | Период совпадает? | Правила BUY/SELL/NEUTRAL в коде (raw) | Известные границы | Что неизвестно про TU | Нужно сравнить | Статус |
|---|---|---|---|---|---|---|---|---|---|
| 1 | RSI (14) | `100−100/(1+RS)`; RS=EWM(gain)/EWM(loss), alpha=1/14, adjust=False, min_periods=14 (Wilder RMA, рекурсивная инициализация pandas, без SMA-сида); avg_loss=0 & avg_gain>0 → 100 | Нет | Период 14 не подтверждён | raw: ≤30 Oversold, ≥70 Overbought, иначе midline 50 (≥50 Buy, <50 Sell). TU-проекция: >50 Buy, <50 Sell, =50 Neutral | 0–100 | Период, seed сглаживания, полоса нейтральности (возможно 45–55), округление | Значения+статусы на 30m/1h в разных состояниях рынка | **PARTIALLY VERIFIED** (midline-50 наблюдалась публично; формула/значения не подтверждены) |
| 2 | MACD (12,26,9) | `EMA(12)−EMA(26)`, signal=`EMA(MACD,9)` (span-EMA, рекурсивная инициализация) | Нет | Не подтверждён | raw: MACD vs signal. TU-проекция: Unverified | — | Правило TU (вероятно zero-line: MACD>0 Buy), периоды, округление | Значения + статусы около нуля и в трендах | **UNVERIFIED** |
| 3 | Stochastic RSI (14, K=3, D=3) | raw %K=100·(RSI14−LLV14)/(HHV14−LLV14); отображаемый %K=SMA(raw,3); %D=SMA(%K,3) | Нет | Не подтверждён | raw: ≤20 Oversold, ≥80 Overbought, midline 50 (включительно). TU: Unverified | 0–100 | Сглаживание RSI перед стохом, периоды k/d, пороги, правило середины (публичные примеры противоречат) | Значения+статусы | **UNVERIFIED** |
| 4 | PPO (12,26,9) | `100·(EMA12−EMA26)/EMA26`; signal=EMA9; статус PPO vs signal | Нет | Не подтверждён | raw: PPO vs signal. TU: Unverified | — | Правило статуса TU (zero-line vs signal), периоды | Значения+статусы | **UNVERIFIED** |
| 5 | CCI (20) | `(TP−SMA20(TP))/(0.015·MAD20)`, TP=(H+L+C)/3 | Нет | Не подтверждён | raw: ≤−100 Oversold, ≥100 Overbought, >0 Buy, <0 Sell (=0 → Sell). TU: Unverified | ±100 и шире | Пороги TU, правило середины, период | Значения+статусы | **UNVERIFIED** |
| 6 | Williams %R (14) | `−100·(HH14−C)/(HH14−LL14)` | Нет | Не подтверждён | raw: ≤−80 Oversold, ≥−20 Overbought, >−50 Buy, <−50 Sell. TU: Unverified | −80/−20 | Пороги (снимок у границы противоречил простому бакету), период | Значения+статусы у границ | **UNVERIFIED** |
| 7 | Ultimate Oscillator (7,14,28) | `100·(4·A7+2·A14+A28)/7`; A=ΣBP/ΣTR (простые суммы); BP=C−min(L,prevC); TR=max(H−L,|H−prevC|,|L−prevC|) | Нет | Не подтверждён | TU-проекция: ≤30 Oversold, ≥70 Overbought, середина Neutral (extreme-only) | 30/70 | Формула (Wilder vs простые суммы), пороги | Значения+статусы в экстремумах | **PARTIALLY VERIFIED** (extreme-only 30/70 согласуется с публичной панелью) |
| 8 | ADX (14) + +DI/−DI | DM из diff H/L; ATR, +DI, −DI, DX сглажены EWM(alpha=1/14); ADX=EWM(DX) | Нет | Не подтверждён | raw: ADX<20 Neutral; ≥20 Buy/+DI>−DI, Sell/−DI≥+DI. TU: Unverified | 20 | Направляющее правило TU (DI не публикуются), seed сглаживания | Значения ADX+статусы при ADX≈20 | **UNVERIFIED** |
| 9 | Awesome Oscillator (5,34) | `SMA((H+L)/2,5)−SMA((H+L)/2,34)` | Нет | Не подтверждён | raw: >0 Buy, ≤0 Sell. TU: Unverified | 0 | Правило TU (возможно zero-line+Neutral), периоды | Значения+статусы | **UNVERIFIED** |
| 10 | Momentum (20) | `100·C/C[−20]` | Нет | Не подтверждён | raw: >100 Buy, ≤100 Sell. TU: Unverified | 100 | Правило TU, период | Значения+статусы | **UNVERIFIED** |
| 11 | Ichimoku (9,26,52, сдвиг 26) | Tenkan=(HH9+LL9)/2; Kijun=(HH26+LL26)/2; SenkouA/B сдвинуты +26; статус: цена vs видимая облачная граница (внутри облака Neutral); выводится Kijun | Нет | Не подтверждён | raw: Buy выше облака, Sell ниже, Neutral внутри. TU: Unverified | — | Логика статуса TU (цена vs Kijun? Tenkan vs Kijun?), периоды, что выводится в колонке значений | Значения+статусы | **UNVERIFIED** |
| 12 | HMA (5,9) | `HMA(p)=WMA(2·WMA(C,p//2)−WMA(C,p), int(√p))`; p=5→WMA(...,2), p=9→WMA(...,3); per-HMA статус: цена vs HMA | Нет | Не подтверждён | TU-строка — композит HMA5+HMA9 (components), статус Unverified | — | Правило комбинирования (оба согласны? цена vs оба?), периоды | Значения HMA5/HMA9+статус строки | **UNVERIFIED** |
| 13 | Bull Bear Power (13) | BullPower=H−EMA13; BearPower=L−EMA13 (Elder); TU-строка — композит (components bull/bear), value=None | Нет | Не подтверждён | raw: Bull>0 Buy; Bear<0 Sell, ≥0 Buy. TU: Unverified | 0 | Формула TU (возможно Bull+Bear), правило статуса | Значения bull/bear+статус строки | **UNVERIFIED** |

### 12 скользящих средних

SMA/EMA × периоды 5, 10, 20, 50, 100, 200.

| Параметры | Формула в коде | Подтв. TU | Правило в коде | Что неизвестно | Статус |
|---|---|---|---|---|---|
| SMA(p), p∈{5,10,20,50,100,200} | rolling mean, min_periods=p | Нет | цена>SMA → Buy, иначе Sell (= → Sell) | округление, поведение при равенстве | PARTIALLY VERIFIED: направление spot-checked 36/36 на 5m; значения и другие ТФ не проверены |
| EMA(p), p∈{5,10,20,50,100,200} | ewm span=p, adjust=False, min_periods=p (рекурсивная инициализация от первого бара, без SMA-сида) | Нет | цена>EMA → Buy, иначе Sell | seed (SMA-seed vs recursive), округление | PARTIALLY VERIFIED (то же) |

### Ключевые замечания к формулам

- **Инициализация Wilder RMA / EMA**: pandas `ewm(alpha=1/14, adjust=False)`
  начинает рекурсию с первого значения, а не с классического SMA-сида Уайлдера.
  На длинной истории разница исчезающе мала, на короткой (менее ~5 периодов)
  существенна. Seed, который использует TU, неизвестен — при калибровке
  коротких историй это первый кандидат на расхождение.
- **MACD**: raw-правило кода — пересечение MACD/signal; публичные примеры TU
  согласуются с направлением zero-line. В TU-проекции честно Unverified.
- **Статусные симметрии**: AO=0, Momentum=100, MA=цена → Sell (не Neutral) —
  произвольный выбор кода, не подтверждён TU.
- **StochRSI**: код не сглаживает RSI перед LLV/HHV; часть платформ
  использует RMA. Может дать систематическое расхождение.

---

## 3. Что сделано в этой ветке (задачи 2–4 ТЗ)

### Калибровочный стенд (задача 3)

- `astra_bot/research/tu_calibration_stand.py` — загрузка ручных снимков
  (CSV/JSON), нормализация статусов (Buy/Sell/Neutral, fail-closed),
  разрешение выравнивания БЕЗ выдумывания времени закрытия TU-свечи:
  - `tu_close_time_anchored` — только если снимок содержит явное
    timezone-aware время закрытия, совпавшее с последней закрытой свечой
    BingX;
  - `observed_time_anchor_synchronization_unconfirmed` — время закрытия
    неизвестно → синхронизация НЕПОДТВЕРЖДЕНА (числовое совпадение не
    доказывает эквивалентность формул);
  - наивные (без таймзоны) отметки времени отбрасываются, а не
    интерпретируются как UTC.
- `scripts/tu_calibration_stand.py` — CLI: снимок → свечи BingX (read-only)
  → расчёт ASTRA на якорном времени → отчёт JSON + сводка. Всегда
  `calibration_changed=False`, `entry_eligible=False`.
- Шаблоны: `docs/examples/tu_manual_snapshot_template.{csv,json}`;
  инструкция: `docs/TU_CALIBRATION_STAND.md`.
- Проверено на живых данных BingX: BTC-USDT 30m, полная панель 25 строк,
  unconfirmed-синхронизация отражена корректно.

### Исторический replay (задача 4)

- `astra_bot/research/tu_replay.py` — нормализация klines BingX (дедуп,
  контроль дыр `kline_gap_detected`, отсечение формирующегося бара),
  пагинированная загрузка, per-bar история через `calculate_indicator_history`,
  манифест, явно отказывающийся называть это TU-backtest
  (`is_tu_backtest=False`, `label=bingx_indicator_replay_not_a_tu_backtest`).
- `scripts/tu_replay_history.py` — CLI: 5 символов (BTC, ETH, SOL, HYPE,
  INJ) × 7 ТФ (5m, 15m, 30m, 1h, 4h, 1d, 1w), по умолчанию 1100 закрытых
  баров (полный прогрев EMA200), CSV per-bar + `replay_summary.json`.
- Полный прогон: **34/35 успешно**; ETH-USDT 1w корректно fail-closed — в
  данных BingX дыра 2022-09-19 → 2022-10-03 (неделя отсутствует), расчёт
  через дыру не выполняется.

### Безопасность торговли (задача 5)

Торговый контур не изменён ни на одну строку: `live_arm.py`,
`zeus_live_clock.py`, executor, broker, leverage, sizing, risk-limits,
routing — нетронуты. Live-clock не запускался, DEMO-ордера не создавались.
Реконструированные, но неподтверждённые сигналы не могут стать торговыми:

- все выходы research-модулей несут `entry_eligible=False`,
  `status_calibrated=False`;
- `evaluate_tu_timeframe_agreement` требует `status_calibrated=True` и
  `entry_eligible=True` — сегодня это конструктивно недостижимо;
- единственный путь TU-кандидата в VST — `tu_demo_feed.produce_tu_pending`,
  который включается только `TU_DEMO_ENABLED=1`+`ZEUS_VST=1`+
  `ZEUS_MAINNET=0` и потребляет снапшоты poller'а, а не реконструкцию.

---

## 4. Ошибки и расхождения текущей реализации

1. **Статус MACD в raw-расчёте** (MACD vs signal) вероятно не соответствует
   TU (публичные примеры — zero-line). Проявление: raw-статус для
   пользовательской панели; в TU-проекции уже Unverified.
2. **Seed EMA/RMA** (рекурсивный pandas vs SMA-сид Уайлдера/классический
   EMA) — потенциальное систематическое расхождение на коротких историях;
   затрагивает EMA MA-строк, MACD, PPO, RSI, ADX/ATR.
3. **Равенство нулю/середине** (CCI=0, AO=0, Momentum=100, MA=цена,
   BearPower=0) код относит к Sell — произвольное правило, не подтверждено
   TU.
4. **Дублирование статусной логики** между `_zone_direction`
   (snapshot) и `_zone` (history): риск дрейфа; смягчено тестом равенства
   последнего бара.
5. **Ichimoku**: код сравнивает цену с видимым облаком (стандарт), но
   TU-правило неизвестно (возможен price vs Kijun); выводимое значение —
   Kijun, колонка TU может показывать иное.
6. **StochRSI без сглаживания RSI перед LLV/HHV** — возможное отличие от
   части реализаций.
7. **ETH-USDT 1w**: дыра в данных BingX (2022-09) — replay fail-closed,
   ограничение источника данных, а не кода.
8. **Таргет 2R TU-кандидата** выводится из свечей BingX, а не из TU —
   честно задокументировано в коде и PR, но это не «цель TU».

## 5. Данные, недоступные без ручного сравнения с интерфейсом TU

- Числовые значения всех 13 индикаторов и 12 MA по TU (TU API отдаёт только
  счётчики голосов; автосбор не используется).
- Пороги и правила статусов 13 строк (подтверждены частично только:
  RSI midline 50, UO extreme-only 30/70, направление MA).
- Периоды и seed сглаживания каждого индикатора TU.
- Время закрытия TU-свечи (в payload TU отсутствует) — единственный путь к
  verified-выравниванию: ручная фиксация в снимке.
- Композитные правила строк HMA и Bull Bear Power.
- Исторические значения TU (архива не существует) — поэтому replay не
  является TU-backtest.
- Округление/точность отображения TU.

## 6. Предложение по безопасной архитектуре

```
Слой A. Реконструкция (research, чистый расчёт)
  tu_indicator_reconstruction.py, tu_indicator_history.py, tu_replay.py
  вход: свечи BingX; выход: 27 значений + 13-строчная TU-проекция,
  всегда entry_eligible=False, status_calibrated=False.

Слой B. Калибровка (research, только ручные снимки владельца)
  tu_calibration_stand.py + шаблоны CSV/JSON +
  aggregate_tu_panel_snapshots (только alignment_verified пары входят
  в метрики). Статус VERIFIED для строки панели присваивается только
  при N≥5 выровненных снимков в разных состояниях рынка (по решению
  владельца), с явной записью в журнал калибровки.

Слой C. Источник TU-голосов (decision, изолирован, off по умолчанию)
  tu_public_api.py + poll_tu_signals.py + tu_demo_feed.py.
  Автоматизированный polling в zeus-live-clock.yml отключить до явного
  слова владельца (недокументированный endpoint). Playwright-путь
  (tu_signal_source.py) удалить как устаревший.

Слой D. Торговое исполнение (без изменений)
  live_arm + executor. TU-кандидаты попадают сюда только из слоя C при
  явном включении владельцем. Реконструкция (слой A) не подключается к
  сделкам, пока калибровка (слой B) не подтвердит эквивалентность.
```

Переход вердиктов: строка панели получает статус VERIFIED только через
журнал калибровки слоя B; до этого все неподтверждённые статусы остаются
Unverified и не участвуют в торговых решениях.
