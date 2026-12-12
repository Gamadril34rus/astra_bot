# Архив результатов TU-реконструкции ASTRA BOT — 2026-12-11

Исследовательская ветка research/tu-control-verification-20261211, коммит d7df837 (d7df83758d864aaaf181890bc6810f454200589c),
созданная поверх aa01dbf (ветка research/tu-reconstruction-finish-20261211),
которая в свою очередь построена на fix/tu-public-api-vst-20261211 (PR #476).
master, REAL, live-clock, риск-параметры не затронуты; push и merge не выполнялись.

## Состав

- `reports/` — отчёты и артефакты двух раундов:
  - раунд 1 (aa01dbf): tu_reconstruction_report.docx/.pdf — отчёт реконструкции,
    tu_indicator_status_matrix.xlsx — матрица статусов 25 строк,
    tu_replay_summary.json — сводка replay 5×7, tu_manual_comparison/ —
    демо-панель, демо-отчёт калибровки и шаблоны снимков;
  - раунд 2 (d7df837, контрольная верификация): tu_control_verification_report.docx/.pdf,
    tu_control/control_report.json (контроль стенда, 9/9),
    tu_control/formula_variants_report.json (числа расхождений RSI/MACD),
    TU_MANUAL_CAPTURE_PROTOCOL.md — протокол ручного снятия.
- `code/` — самодостаточное TU-ядро исходников на коммите d7df837
  (извлечено `git archive`, ровно состояние коммита): research-модули,
  TU-адаптеры и consumer, TU-тесты, CLI-стенды, документация и
  workflow-интеграция для анализа остаточных зависимостей (задача 1).
  Тяжёлые runtime-данные models/*.jsonl и live-модули вне TU-ядра
  (например, astra_bot/decision/live_arm) в архив не входят.
- `manifest.json` — каждый файл с SHA256 и размером.

## Подтверждённые результаты тестов

101 passed, 0 failed — полный TU-набор на d7df837 (83 прежних + 10 контрольных + 8 по вариантам формул); контрольный runner scripts/tu_calibration_control.py — 9/9 сценариев PASS; ruff (E/F/W/I/B/UP/SIM/PIE/RUF, line-length 100) — без замечаний

## Как воспроизвести

```bash
cd code
PYTHONPATH=. python -m pytest tests/research tests/test_tu_indicator_history.py \
  tests/test_tu_signal_consensus.py tests/test_tu_signal_source.py \
  tests/unit/test_tu_demo_feed.py tests/unit/test_tu_public_api.py \
  tests/unit/test_poll_tu_signals_api.py tests/test_live_clock_structure.py \
  tests/test_live_arm_wiring.py tests/test_live_clock_workflow_resilience.py
PYTHONPATH=. python scripts/tu_calibration_control.py   # 9/9, без сети
```

## Статус

Реконструкция НЕ завершена: реальных сравнений с интерфейсом TU нет,
формулы остаются UNVERIFIED / PARTIALLY VERIFIED. Следующий шаг —
ручные снимки владельца по docs/TU_MANUAL_CAPTURE_PROTOCOL.md
(копия в reports/tu_control/) и прогон стенда:

```bash
PYTHONPATH=. python scripts/tu_calibration_stand.py --snapshot <файл> --bars 1100
```

Архив данных ручного снятия TU за 2026-12-10 (DOM/скриншоты/normalized)
передаётся отдельным файлом tu_archive_ASTRA_BOT_2026-12-10.zip
и сюда намеренно не вкладывается.
