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

