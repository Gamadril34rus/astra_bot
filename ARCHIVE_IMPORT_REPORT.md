# ARCHIVE_IMPORT_REPORT — tu_reconstruction_archive_2026-12-11

- **Дата импорта:** 2026-12-12
- **Задача:** перенос содержимого архива `tu_reconstruction_archive_2026-12-11.zip` (источник по заданию: Google Drive) в отдельную исследовательскую ветку
- **Целевая ветка:** `research/tu-archive-review-20261211`
- **Рабочая копия архива:** `download/tu_reconstruction_archive_2026-12-11.zip`

## 1. Источник

- **Архив:** `tu_reconstruction_archive_2026-12-11.zip`
- **Размер:** 5 700 396 байт
- **SHA-256 архива:** `c46dfab46cce202863ea95f60da2bafff4a1fcaed5f1dc63899638a4d4889f2e`
- **Состав:** 82 записей: 66 файлов, 16 каталогов; корневой каталог архива — `tu_reconstruction_2026-12-11/`
- **Заявленный источник сборки архива (по manifest.json):** репозиторий `Gamadril34rus/astra_bot`, ветка `research/tu-control-verification-20261211`, коммит `d7df83758d864aaaf181890bc6810f454200589c` (база: `aa01dbf3b4a881a5f0c49d41b494049964f26746`); «код» — TU-подмножество исходников коммита d7df837 (без `models/*.jsonl`)

## 2. Целевая ветка и база

- Новая ветка `research/tu-archive-review-20261211` создана от `research/tu-reconstruction-finish-20261211` @ `d31f5f692a9b837e8b0ba42f57c932d03532006c` (состояние на origin/GitHub)
- У ветки-базы существует локальная непушенная версия `aa01dbf` (= `d31f5f6` + 4 файла: `docs/TU_CALIBRATION_STAND.md`, `docs/TU_RECONSTRUCTION_REPORT.md`, `tests/research/test_tu_calibration_stand.py`, `tests/research/test_tu_replay.py`). Все 4 файла входят в импортируемый архив, потерь контента нет.
- `master` не изменялся; merge и объединение PR не выполнялись; торговые настройки, риск/плечо/сайзинг/маршрутизация ордеров не затрагивались.

## 3. Проверка целостности

- **Тест zip (`unzip -t`):** ошибок не обнаружено
- **Сверка с manifest.json:** 65/65 файлов совпали по размеру и SHA-256; расхождений: 0
- **Полный состав:** 66 файлов в архиве = 65 файлов из манифеста + `manifest.json` (манифест себя не перечисляет)
- **Повторная сверка после копирования в ветку:** все SHA-256 совпали, искажений: 0
- **Полнота распаковки:** 66/66 файлов распакованы, каталогов: 16

## 4. Размещение и защита от перезаписи

- Архив добавлен **целиком под собственным корнем**: `tu_reconstruction_2026-12-11/` (`code/`, `reports/`, `README.md`, `manifest.json`) — структура каталогов сохранена.
- **Существующие файлы ветки не перезаписаны** (0 перезаписей): для каждого совпадающего пути обе версии сосуществуют — базовая в корне репозитория (`<путь>`) и архивная (`tu_reconstruction_2026-12-11/code/<путь>`).
- Различия между версиями перечислены в разделе 5.
- **.gitignore:** 13 файлов из `tu_reconstruction_2026-12-11/reports/` подпадают под шаблон `reports/` и добавлены принудительно (`git add -f`, как ранее для `models/`):
  - `tu_reconstruction_2026-12-11/reports/tu_control/TU_MANUAL_CAPTURE_PROTOCOL.md`
  - `tu_reconstruction_2026-12-11/reports/tu_control/control_report.json`
  - `tu_reconstruction_2026-12-11/reports/tu_control/formula_variants_report.json`
  - `tu_reconstruction_2026-12-11/reports/tu_control_verification_report.docx`
  - `tu_reconstruction_2026-12-11/reports/tu_control_verification_report.pdf`
  - `tu_reconstruction_2026-12-11/reports/tu_indicator_status_matrix.xlsx`
  - `tu_reconstruction_2026-12-11/reports/tu_manual_comparison/astra_current_panel_BTC-USDT_30m.json`
  - `tu_reconstruction_2026-12-11/reports/tu_manual_comparison/calibration_demo_report_BTC-USDT_30m.json`
  - `tu_reconstruction_2026-12-11/reports/tu_manual_comparison/tu_manual_snapshot_template.csv`
  - `tu_reconstruction_2026-12-11/reports/tu_manual_comparison/tu_manual_snapshot_template.json`
  - `tu_reconstruction_2026-12-11/reports/tu_reconstruction_report.docx`
  - `tu_reconstruction_2026-12-11/reports/tu_reconstruction_report.pdf`
  - `tu_reconstruction_2026-12-11/reports/tu_replay_summary.json`

## 5. Сравнение с существующими файлами ветки

### 5.1 Каталог `code/` (51 файлов → соответствующие пути в корне репозитория)

| # | Путь в ветке | Статус | Детали |
|---|---|---|---|
| 1 | `.github/workflows/zeus-live-clock.yml` | IDENTICAL | байтово идентичен архивной копии |
| 2 | `astra_bot/decision/tu_demo_feed.py` | IDENTICAL | байтово идентичен архивной копии |
| 3 | `astra_bot/decision/tu_public_api.py` | IDENTICAL | байтово идентичен архивной копии |
| 4 | `astra_bot/decision/tu_signal_consensus.py` | IDENTICAL | байтово идентичен архивной копии |
| 5 | `astra_bot/decision/tu_signal_source.py` | IDENTICAL | байтово идентичен архивной копии |
| 6 | `astra_bot/research/__init__.py` | IDENTICAL | байтово идентичен архивной копии |
| 7 | `astra_bot/research/bsr/__init__.py` | IDENTICAL | байтово идентичен архивной копии |
| 8 | `astra_bot/research/bsr/basis.py` | IDENTICAL | байтово идентичен архивной копии |
| 9 | `astra_bot/research/bsr/binance_spot_recorder.py` | IDENTICAL | байтово идентичен архивной копии |
| 10 | `astra_bot/research/bsr/bingx_public.py` | IDENTICAL | байтово идентичен архивной копии |
| 11 | `astra_bot/research/bsr/capture_audit.py` | IDENTICAL | байтово идентичен архивной копии |
| 12 | `astra_bot/research/bsr/clock_sync.py` | IDENTICAL | байтово идентичен архивной копии |
| 13 | `astra_bot/research/bsr/economics.py` | IDENTICAL | байтово идентичен архивной копии |
| 14 | `astra_bot/research/bsr/features.py` | IDENTICAL | байтово идентичен архивной копии |
| 15 | `astra_bot/research/bsr/models.py` | IDENTICAL | байтово идентичен архивной копии |
| 16 | `astra_bot/research/bsr/websocket_recorder.py` | IDENTICAL | байтово идентичен архивной копии |
| 17 | `astra_bot/research/isolated_shadow.py` | IDENTICAL | байтово идентичен архивной копии |
| 18 | `astra_bot/research/tu_calibration_stand.py` | IDENTICAL | байтово идентичен архивной копии |
| 19 | `astra_bot/research/tu_formula_variants.py` | NEW | нет такого пути в ветке (новый файл) |
| 20 | `astra_bot/research/tu_indicator_history.py` | IDENTICAL | байтово идентичен архивной копии |
| 21 | `astra_bot/research/tu_indicator_reconstruction.py` | IDENTICAL | байтово идентичен архивной копии |
| 22 | `astra_bot/research/tu_replay.py` | IDENTICAL | байтово идентичен архивной копии |
| 23 | `docs/TU_CALIBRATION_STAND.md` | NEW | нет такого пути в ветке (новый файл) |
| 24 | `docs/TU_MANUAL_CAPTURE_PROTOCOL.md` | NEW | нет такого пути в ветке (новый файл) |
| 25 | `docs/TU_RECONSTRUCTION_REPORT.md` | NEW | нет такого пути в ветке (новый файл) |
| 26 | `docs/TU_SIGNAL_INTEGRATION.md` | IDENTICAL | байтово идентичен архивной копии |
| 27 | `docs/examples/generate_trade_cards.py` | IDENTICAL | байтово идентичен архивной копии |
| 28 | `docs/examples/trade_card_minus.png` | IDENTICAL | байтово идентичен архивной копии |
| 29 | `docs/examples/trade_card_plus.png` | IDENTICAL | байтово идентичен архивной копии |
| 30 | `docs/examples/trade_chart_sample.png` | IDENTICAL | байтово идентичен архивной копии |
| 31 | `docs/examples/tu_manual_snapshot_template.csv` | IDENTICAL | байтово идентичен архивной копии |
| 32 | `docs/examples/tu_manual_snapshot_template.json` | IDENTICAL | байтово идентичен архивной копии |
| 33 | `pyproject.toml` | IDENTICAL | байтово идентичен архивной копии |
| 34 | `requirements.txt` | IDENTICAL | байтово идентичен архивной копии |
| 35 | `scripts/poll_tu_signals.py` | IDENTICAL | байтово идентичен архивной копии |
| 36 | `scripts/tu_calibration_control.py` | NEW | нет такого пути в ветке (новый файл) |
| 37 | `scripts/tu_calibration_stand.py` | IDENTICAL | байтово идентичен архивной копии |
| 38 | `scripts/tu_replay_history.py` | IDENTICAL | байтово идентичен архивной копии |
| 39 | `scripts/zeus_live_clock.py` | IDENTICAL | байтово идентичен архивной копии |
| 40 | `tests/research/test_tu_calibration_control.py` | NEW | нет такого пути в ветке (новый файл) |
| 41 | `tests/research/test_tu_calibration_stand.py` | NEW | нет такого пути в ветке (новый файл) |
| 42 | `tests/research/test_tu_formula_variants.py` | NEW | нет такого пути в ветке (новый файл) |
| 43 | `tests/research/test_tu_replay.py` | NEW | нет такого пути в ветке (новый файл) |
| 44 | `tests/test_live_clock_structure.py` | IDENTICAL | байтово идентичен архивной копии |
| 45 | `tests/test_live_clock_workflow_resilience.py` | IDENTICAL | байтово идентичен архивной копии |
| 46 | `tests/test_tu_indicator_history.py` | IDENTICAL | байтово идентичен архивной копии |
| 47 | `tests/test_tu_signal_consensus.py` | IDENTICAL | байтово идентичен архивной копии |
| 48 | `tests/test_tu_signal_source.py` | IDENTICAL | байтово идентичен архивной копии |
| 49 | `tests/unit/test_poll_tu_signals_api.py` | IDENTICAL | байтово идентичен архивной копии |
| 50 | `tests/unit/test_tu_demo_feed.py` | IDENTICAL | байтово идентичен архивной копии |
| 51 | `tests/unit/test_tu_public_api.py` | IDENTICAL | байтово идентичен архивной копии |

**Итог по `code/`:** идентичных — 42, отличаются — 0, новых (нет в ветке) — 9.

### 5.2 Файлы вне `code/` (15: `README.md`, `manifest.json`, `reports/`)

Прямых аналогов по пути в ветке нет — добавлены как новые:
- `tu_reconstruction_2026-12-11/README.md`
- `tu_reconstruction_2026-12-11/manifest.json`
- `tu_reconstruction_2026-12-11/reports/tu_control/TU_MANUAL_CAPTURE_PROTOCOL.md`
- `tu_reconstruction_2026-12-11/reports/tu_control/control_report.json`
- `tu_reconstruction_2026-12-11/reports/tu_control/formula_variants_report.json`
- `tu_reconstruction_2026-12-11/reports/tu_control_verification_report.docx`
- `tu_reconstruction_2026-12-11/reports/tu_control_verification_report.pdf`
- `tu_reconstruction_2026-12-11/reports/tu_indicator_status_matrix.xlsx`
- `tu_reconstruction_2026-12-11/reports/tu_manual_comparison/astra_current_panel_BTC-USDT_30m.json`
- `tu_reconstruction_2026-12-11/reports/tu_manual_comparison/calibration_demo_report_BTC-USDT_30m.json`
- `tu_reconstruction_2026-12-11/reports/tu_manual_comparison/tu_manual_snapshot_template.csv`
- `tu_reconstruction_2026-12-11/reports/tu_manual_comparison/tu_manual_snapshot_template.json`
- `tu_reconstruction_2026-12-11/reports/tu_reconstruction_report.docx`
- `tu_reconstruction_2026-12-11/reports/tu_reconstruction_report.pdf`
- `tu_reconstruction_2026-12-11/reports/tu_replay_summary.json`

Сноска о локальных неотслеживаемых артефактах (не входят в ветку, только в рабочую копию):
- reports/tu_control/control_report.json ↔ research_output/tu_control/control_report.json (неотслеживаемый): идентичны

### 5.3 Отсутствующие в архиве TU-файлы ветки (справочно)

Архив — TU-подмножество: в ветке-базе есть TU-файлы, не вошедшие в архив (например, `models/tu_signal_journal.jsonl`, `models/tu_signal_latest.json`, `models/tu_signal_poll_status.json`, `models/tu_signal_state.json` — состояния опроса TU API, осознанно исключённые из архива). Они остаются в ветке без изменений.

## 6. Проверка открываемости файлов

- Проверено 66 файлов: `.py` — синтаксис (ast), `.json` — парсинг, `.csv` — парсинг, `.toml` — парсинг, `.md`/`.yml`/`.txt` — UTF-8, `.png` — сигнатура PNG+IEND, `.pdf` — сигнатура %PDF-+%%EOF, `.docx`/`.xlsx` — OOXML (zip + `[Content_Types].xml`).
- **Все файлы открываются/парсятся корректно, проблем нет.**

## 7. Добавленные файлы (полный перечень)

- `tu_reconstruction_2026-12-11/README.md`
- `tu_reconstruction_2026-12-11/code/.github/workflows/zeus-live-clock.yml`
- `tu_reconstruction_2026-12-11/code/astra_bot/decision/tu_demo_feed.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/decision/tu_public_api.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/decision/tu_signal_consensus.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/decision/tu_signal_source.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/__init__.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/bsr/__init__.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/bsr/basis.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/bsr/binance_spot_recorder.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/bsr/bingx_public.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/bsr/capture_audit.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/bsr/clock_sync.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/bsr/economics.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/bsr/features.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/bsr/models.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/bsr/websocket_recorder.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/isolated_shadow.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/tu_calibration_stand.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/tu_formula_variants.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/tu_indicator_history.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/tu_indicator_reconstruction.py`
- `tu_reconstruction_2026-12-11/code/astra_bot/research/tu_replay.py`
- `tu_reconstruction_2026-12-11/code/docs/TU_CALIBRATION_STAND.md`
- `tu_reconstruction_2026-12-11/code/docs/TU_MANUAL_CAPTURE_PROTOCOL.md`
- `tu_reconstruction_2026-12-11/code/docs/TU_RECONSTRUCTION_REPORT.md`
- `tu_reconstruction_2026-12-11/code/docs/TU_SIGNAL_INTEGRATION.md`
- `tu_reconstruction_2026-12-11/code/docs/examples/generate_trade_cards.py`
- `tu_reconstruction_2026-12-11/code/docs/examples/trade_card_minus.png`
- `tu_reconstruction_2026-12-11/code/docs/examples/trade_card_plus.png`
- `tu_reconstruction_2026-12-11/code/docs/examples/trade_chart_sample.png`
- `tu_reconstruction_2026-12-11/code/docs/examples/tu_manual_snapshot_template.csv`
- `tu_reconstruction_2026-12-11/code/docs/examples/tu_manual_snapshot_template.json`
- `tu_reconstruction_2026-12-11/code/pyproject.toml`
- `tu_reconstruction_2026-12-11/code/requirements.txt`
- `tu_reconstruction_2026-12-11/code/scripts/poll_tu_signals.py`
- `tu_reconstruction_2026-12-11/code/scripts/tu_calibration_control.py`
- `tu_reconstruction_2026-12-11/code/scripts/tu_calibration_stand.py`
- `tu_reconstruction_2026-12-11/code/scripts/tu_replay_history.py`
- `tu_reconstruction_2026-12-11/code/scripts/zeus_live_clock.py`
- `tu_reconstruction_2026-12-11/code/tests/research/test_tu_calibration_control.py`
- `tu_reconstruction_2026-12-11/code/tests/research/test_tu_calibration_stand.py`
- `tu_reconstruction_2026-12-11/code/tests/research/test_tu_formula_variants.py`
- `tu_reconstruction_2026-12-11/code/tests/research/test_tu_replay.py`
- `tu_reconstruction_2026-12-11/code/tests/test_live_clock_structure.py`
- `tu_reconstruction_2026-12-11/code/tests/test_live_clock_workflow_resilience.py`
- `tu_reconstruction_2026-12-11/code/tests/test_tu_indicator_history.py`
- `tu_reconstruction_2026-12-11/code/tests/test_tu_signal_consensus.py`
- `tu_reconstruction_2026-12-11/code/tests/test_tu_signal_source.py`
- `tu_reconstruction_2026-12-11/code/tests/unit/test_poll_tu_signals_api.py`
- `tu_reconstruction_2026-12-11/code/tests/unit/test_tu_demo_feed.py`
- `tu_reconstruction_2026-12-11/code/tests/unit/test_tu_public_api.py`
- `tu_reconstruction_2026-12-11/manifest.json`
- `tu_reconstruction_2026-12-11/reports/tu_control/TU_MANUAL_CAPTURE_PROTOCOL.md`
- `tu_reconstruction_2026-12-11/reports/tu_control/control_report.json`
- `tu_reconstruction_2026-12-11/reports/tu_control/formula_variants_report.json`
- `tu_reconstruction_2026-12-11/reports/tu_control_verification_report.docx`
- `tu_reconstruction_2026-12-11/reports/tu_control_verification_report.pdf`
- `tu_reconstruction_2026-12-11/reports/tu_indicator_status_matrix.xlsx`
- `tu_reconstruction_2026-12-11/reports/tu_manual_comparison/astra_current_panel_BTC-USDT_30m.json`
- `tu_reconstruction_2026-12-11/reports/tu_manual_comparison/calibration_demo_report_BTC-USDT_30m.json`
- `tu_reconstruction_2026-12-11/reports/tu_manual_comparison/tu_manual_snapshot_template.csv`
- `tu_reconstruction_2026-12-11/reports/tu_manual_comparison/tu_manual_snapshot_template.json`
- `tu_reconstruction_2026-12-11/reports/tu_reconstruction_report.docx`
- `tu_reconstruction_2026-12-11/reports/tu_reconstruction_report.pdf`
- `tu_reconstruction_2026-12-11/reports/tu_replay_summary.json`

Всего добавлено файлов: 66 + настоящий отчёт `ARCHIVE_IMPORT_REPORT.md`.

## 8. Контроль границ задачи

- Не изменялись: `master`, PR-ы, merge-ы, REAL-режим, live-clock, ордера, риск/плечо/сайзинг/маршрутизация.
- Ветка изолированная (`research/*`), коммит один, изменений вне задачи нет.
- Копия workflow `code/.github/workflows/zeus-live-clock.yml` лежит внутри `tu_reconstruction_2026-12-11/code/…` — на вложенных путях GitHub workflows не активирует, CI не затронут.
