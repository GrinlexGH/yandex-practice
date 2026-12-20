## Стэк:

backend: Python 3.12+, Django
DB: PostgreSQL, dbmate (миграции)
инструменты: docker

## Все команды запускаются в root папке репозитория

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

У Tavily нет постраничной выдачи: один запрос возвращает максимум 20 результатов.
Чтобы получить больше, глобальный поиск делает несколько запросов подряд и после
каждого добавляет домены найденных сайтов в exclude_domains, так что следующий запрос
вынужден искать на других сайтах. Одна «страница» = один запрос = 1 кредит
(search_depth=basic; advanced - 2 кредита).

Важно: это не «следующие результаты в порядке рейтинга», а «ещё 20 сайтов по теме».
Релевантность с каждой страницей падает.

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
    python tavily_search_table.py "python tutorial" -p 3 -o results.csv
    python tavily_search_table.py "python tutorial" -p 3 --no-keep-undated
    python tavily_search_table.py "python tutorial" -n 100 -o results.csv
    python tavily_search_table.py "кофейни Казань" -m catalog -c zoon
    python tavily_search_table.py "кофейни Казань" -m both -p 2 -o all.csv
```

## Установка модели Ollama

```bash
ollama pull qwen3.5:4b-q4_K_M
```

Внешние Python-библиотеки для пакета `parser/` не требуются (только стандартная библиотека Python 3.10+).

## Примеры запуска

### 1. Извлечение одного очищенного HTML (через Ollama)

```bash
python -m parser.extractor cites/pozitiv_selected.html -o data/extracted/pozitiv.extracted.json
```

### 2. Нормализация одного JSON (без Ollama)

```bash
python -m parser.normalizer data/extracted/pozitiv.extracted.json -o data/normalized/pozitiv.jsonl
```

### 3. Пакетное извлечение и нормализация (Часть 2)

```bash
# Пакетное извлечение с пропуском уже обработанных страниц
python -m parser.batch extract cites data/extracted --pause 0.5

# Полная нормализация и порционная нормализация с замером времени и памяти
python -m parser.batch normalize data/extracted data/normalized/full.jsonl --report data/reports/full.json
python -m parser.batch normalize data/extracted data/normalized/chunked.jsonl --chunk-size 10 --report data/reports/chunked.json
```

### 4. Сравнение снимков и частичный пересчёт

```bash
python -m parser.diff_snapshots data/normalized/snap_1.jsonl data/normalized/snap_2.jsonl -o data/reports/diff.json
```

### 5. Запуск тестов (включая защиту от prompt injection)

```bash
python -m unittest discover -s tests -v

# Живая проверка устойчивости Qwen на тестовой странице с 5 видами инъекций:
python -m parser.extractor tests/fixtures/injection_attack.html -o data/extracted/injection_test.extracted.json
```