# Парсер и нормализатор прайсов (ветка `parser`)

Универсальный конвейер извлечения и нормализации прайсов услуг с любых сайтов без привязки к вёрстке конкретного сайта. Контракты данных согласованы с ветками `selector` (`selecter9.py`) и `database` (`operations`, `offers`, `scrape_errors`).

## Архитектура

1. **`parser/html_compressor.py`** — универсальное сжатие HTML после `selecter9.py` (на стандартном `html.parser`, без внешних зависимостей): удаляет атрибуты, навигацию, формы и дубли слайдеров, сохраняя таблицы, заголовки и примечания (сжатие в 3.5–18×).
2. **`parser/extractor.py`** — извлекает сырые услуги, цены, цитаты-подтверждения и общие условия страницы (`page_conditions`) через локальную модель Qwen (`qwen3.5:4b-q4_K_M`) в Ollama. Поддерживает адаптивный контекст (`16K`/`32K`/`65K`), автоматическое чанкование и логирование ошибок в формате `scrape_errors`.
3. **`parser/normalizer.py` + `parser/rules/v1.json`** — полностью детерминированная нормализация (без запуска Qwen):
   - классификация 6 типов цен (`exact`, `from`, `range`, `zero_conditional`, `negotiable`, `missing`), включая скрытые «стартовые расценки» из `page_conditions`;
   - маппинг к 5 операциям из `seed_operations.sql` (`battery_replacement`, `thermal_paste_replacement`, `windows_installation`, `dust_cleaning`, `ram_replacement`) с отсечением чистых запчастей (`DDR4`/`DDR5`);
   - валидация всех `CHECK`-ограничений таблицы `offers` (`unit`, `work_scope`, 7 ключей `conditions`, `chk_offers_price_bounds`).
4. **`parser/batch.py`** — пакетный запуск `extract` (с возобновлением без дублей по `content_hash`) и `normalize` (целиком и порциями `--chunk-size` с замером времени и пиковой памяти, плюс сравнение среднего медиан порций с точной общей медианой).
5. **`parser/diff_snapshots.py`** — сравнение двух снимков (`new`, `changed`, `removed`, `unavailable_page`) и частичный пересчёт статистик только по затронутым группам.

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
