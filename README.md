# Морфоразбор и WSD в соцсетевых текстах

Учебный комплект для задания по курсу «Лингвистические основы создания корпусов и датасетов».

## Состав

- `data/raw/items.csv` — реальные публичные Telegram-посты, собранные фиксированным скриптом и обезличенные по ссылкам/контактам/упоминаниям.
- `data/raw/manual_analysis.csv` — ручной анализ типичных ошибок и сложных случаев.
- `data/raw/random_sample_review.csv` — ручной комментарий к показательным случаям из случайной выборки `random_seed=42`.
- `data/raw/phenomena.csv` — примеры неологизмов, омонимии, WSD и дискурсивных явлений.
- `data/raw/source_candidates.csv` — реестр принятых и отклонённых источников с причинами.
- `data/raw/selection_protocol.md` — подробная методика поиска источников и отбора постов.
- `scripts/collect_telegram.py` — воспроизводимый сбор реальных публичных постов через `https://t.me/s/<channel>` без API-токена.
- `scripts/annotate.py` — воспроизводимый пайплайн очистки, токенизации и морфоразбора Natasha.
- `data/processed/` — создаётся пайплайном: очищенные тексты, `tokens.csv`, JSON/CoNLL-U-фрагменты, статистика и `random_sample_seed42.csv` на 100 токенов.
- `reports/morphology_wsd_report.docx` и `reports/morphology_wsd_report.pdf` — готовый отчёт для сдачи.

## Запуск

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/collect_telegram.py --output data/raw/items.csv --candidates data/raw/source_candidates.csv --log data/processed/collection_log.json --start 2026-03-01 --end 2026-05-05 --max-items 60 --min-tokens 5000 --base-source-quota 10
.venv/bin/python scripts/annotate.py --input data/raw/items.csv --out-dir data/processed
```

## Методические решения

Данные собираются только из публичных Telegram web-страниц. Фиксированная методика отбора: реестр кандидатов хранится в `data/raw/source_candidates.csv`; приняты каналы `tproger_official`, `habr_com`, `vcnews`, `rozetked`, `lentachold`; период `2026-03-01` — `2026-05-05`; тип контента — посты; язык — русский; тематика — технологии, ИИ, интернет, цифровые сервисы и общественные обсуждения цифровой среды. Размер корпуса — 60 постов: базовая квота 10 постов на каждый принятый источник, затем добор 10 самых длинных подходящих постов из этих же источников. Ссылки, упоминания, email и телефоны заменяются маркерами, но эмодзи, хештеги, латиница, имена файлов и разговорные формы сохраняются как важные признаки соцсетевого текста.

Natasha выбрана как компактный русскоязычный пайплайн: `Segmenter`, `NewsEmbedding`, `NewsMorphTagger`, `MorphVocab`. Для Python 3.12 в `scripts/annotate.py` добавлен совместимый shim для `inspect.getargspec`, потому что зависимость `pymorphy2` ориентирована на более старые версии Python.

Синтетические данные не используются. Сложные случаи для ручного анализа выбираются из реально собранного корпуса и описаны в `data/raw/manual_analysis.csv` и `data/raw/phenomena.csv`.

## Проверка

Минимальная проверка после запуска:

```bash
.venv/bin/python - <<'PY'
import csv, json
items = list(csv.DictReader(open('data/raw/items.csv', encoding='utf-8')))
tokens = list(csv.DictReader(open('data/processed/tokens.csv', encoding='utf-8')))
stats = json.load(open('data/processed/dataset_stats.json', encoding='utf-8'))
assert stats['documents'] == len(items)
assert len(tokens) == stats['tokens']
assert all(row['lemma'] and row['pos'] for row in tokens)
assert len({row['doc_id'] for row in tokens}) == len(items)
print('ok', stats)
PY
```
