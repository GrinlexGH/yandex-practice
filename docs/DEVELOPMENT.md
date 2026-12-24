## Стэк:

backend: Python 3.12+, Django
DB: PostgreSQL, dbmate (миграции)
инструменты: docker

## Все команды запускаются в root папке репозитория

### Установка зависимостей (`uv`):

```sh
uv sync
```

### Backend:

### БД:

Запустить PostgreSQL (docker):

```sh
docker compose up -d
```

Запустить миграции (с помощью [dbmate cli](https://github.com/amacneil/dbmate)):

```sh
db mate up
```

### Поиск сайтов

Tavily Search API -> CSV таблица (URL, название сайта, дата и время).
Поиск: глобальный (весь веб) и по каталогам (Zoon, 2ГИС или любой домен).

Количество результатов: -n N - нужно N результатов, скрипт сам делает столько запросов
по 20, сколько потребуется (с учётом дубликатов и отброшенных без даты), не более 15
запросов и не более 150 результатов; -p P - ровно P запросов. -n и -p вместе нельзя.

Поиск в каталоге - один запрос с include_domains на каждый каталог (максимум 20
результатов): исключать домены каталога нельзя, поэтому страниц у него нет.

Режимы (-m):
    global   - весь веб (по умолчанию)
    catalog  - только внутри каталогов (-c zoon, -c 2gis или домен; по умолчанию оба)
    both     - глобальный поиск без каталогов, затем каждый каталог;
               в таблице появляется колонка «Источник», повторяющиеся URL убираются

Переменная окружения:
    TAVILY_API_KEY - ключ вида tvly-...

Использование:
```bash
uv run python -m sites_searcher.tavily_search_table "python tutorial" -p 3 -o results.csv
uv run python -m sites_searcher.tavily_search_table "python tutorial" -p 3 --no-keep-undated
uv run python -m sites_searcher.tavily_search_table "python tutorial" -m catalog -c zoon
uv run python -m sites_searcher.tavily_search_table "python tutorial" -m both -p 2 -o all.csv
```

## Установка модели Ollama

```bash
ollama pull qwen3.5:4b-q4_K_M
```

Внешние Python-библиотеки для пакета `src/parser/` не требуются (только стандартная библиотека Python 3.10+).

## Примеры запуска

### 1. Извлечение одного очищенного HTML (через Ollama)

```bash
uv run python -m parser.extractor cites/pozitiv_selected.html -o data/extracted/pozitiv.extracted.json
```

### 2. Нормализация одного JSON (без Ollama)

```bash
uv run python -m parser.normalizer data/extracted/pozitiv.extracted.json -o data/normalized/pozitiv.jsonl
```

### 3. Пакетное извлечение и нормализация (Часть 2)

```bash
# Пакетное извлечение с пропуском уже обработанных страниц
uv run python -m parser.batch extract cites data/extracted --pause 0.5

# Полная нормализация и порционная нормализация с замером времени и памяти
uv run python -m parser.batch normalize data/extracted data/normalized/full.jsonl --report data/reports/full.json
uv run python -m parser.batch normalize data/extracted data/normalized/chunked.jsonl --chunk-size 10 --report data/reports/chunked.json
```

### 4. Сравнение снимков и частичный пересчёт

```bash
uv run python -m parser.diff_snapshots data/normalized/snap_1.jsonl data/normalized/snap_2.jsonl -o data/reports/diff.json
```

### 5. Запуск тестов (включая защиту от prompt injection)

```bash
uv run python -m unittest discover -s tests/parser -v
uv run python -m unittest discover -s tests/analytics -v
uv run python -m unittest discover -s tests/selector -v
uv run python -m unittest discover -s tests/database -v

# Живая проверка устойчивости Qwen на тестовой странице с 5 видами инъекций:
uv run python -m parser.extractor tests/parser/fixtures/injection_attack.html -o data/extracted/injection_test.extracted.json
```

## Запуск пайплайна через PostgreSQL (`pipeline`)

### Весь пайплайн за 1 команду (`run-all`)

```bash
# С поиском сайтов через Tavily:
uv run pipeline run-all \
  --snapshot snap_1 \
  --city moscow \
  --query "ремонт ноутбуков замена термопасты москва прайс" \
  --out data/exports

# Или с импортом сайтов из CSV:
uv run pipeline run-all \
  --snapshot snap_1 \
  --city moscow \
  --csv results.csv \
  --out data/exports

# Если источники уже загружены в таблицу sources (плюс пробный лимит и diff со старым снимком):
uv run pipeline run-all --snapshot snap_2 --limit 5 --diff-with snap_1 --diff-out data/reports/diff.json
```

### Пошаговый запуск

Каждый этап читает необработанные записи из БД и сохраняет результат обратно (поддерживается перезапуск без дублей):

```bash
# 1. Создать снимок
uv run python -m pipeline.cli snapshot create snap_1 --description "Первичный сбор"

# 2. Загрузить источники (через Tavily или из CSV)
uv run python -m pipeline.cli discover-tavily "замена термопасты ноутбук москва прайс" --city moscow -p 2
uv run python -m pipeline.cli discover-csv results.csv --city moscow

# 3. Скачать HTML в raw_pages
uv run python -m pipeline.cli fetch --snapshot snap_1 --pause 1.0

# 4. Очистить HTML через selector9 -> raw_pages.selected_html
uv run python -m pipeline.cli select --snapshot snap_1 --batch-size 1 --threshold 0.5

# 5. Извлечь сырые услуги и условия через Qwen -> extracted_pages
uv run python -m pipeline.cli extract --snapshot snap_1 --pause 0.5

# 6. Нормализовать порциями из extracted_pages -> offers (без запуска LLM)
uv run python -m pipeline.cli normalize --snapshot snap_1 --chunk-size 20

# 7. Завершить снимок и выгрузить аналитику + CSV offers
uv run python -m pipeline.cli snapshot finish snap_1
uv run python -m pipeline.cli analyze --snapshot snap_1 --rule-version v1 --out data/exports

# 8. Сравнить два снимка (Часть 2)
uv run python -m pipeline.cli diff --old snap_1 --new snap_2 --rule-version v1 -o data/reports/diff.json
```
