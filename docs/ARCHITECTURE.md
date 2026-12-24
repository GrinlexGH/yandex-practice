## Архитектура

1. **`parser/html_compressor.py`** — универсальное сжатие HTML после `selecter9.py` (на стандартном `html.parser`, без внешних зависимостей): удаляет атрибуты, навигацию, формы и дубли слайдеров, сохраняя таблицы, заголовки и примечания (сжатие в 3.5–18×).
2. **`parser/extractor.py`** — извлекает сырые услуги, цены, цитаты-подтверждения и общие условия страницы (`page_conditions`) через локальную модель Qwen (`qwen3.5:4b-q4_K_M`) в Ollama. Поддерживает адаптивный контекст (`16K`/`32K`/`65K`), автоматическое чанкование и логирование ошибок в формате `scrape_errors`.
3. **`parser/normalizer.py` + `parser/rules/v1.json`** — полностью детерминированная нормализация (без запуска Qwen):
   - классификация 6 типов цен (`exact`, `from`, `range`, `zero_conditional`, `negotiable`, `missing`), включая скрытые «стартовые расценки» из `page_conditions`;
   - маппинг к 5 операциям из `seed_operations.sql` (`battery_replacement`, `thermal_paste_replacement`, `windows_installation`, `dust_cleaning`, `ram_replacement`) с отсечением чистых запчастей (`DDR4`/`DDR5`);
   - валидация всех `CHECK`-ограничений таблицы `offers` (`unit`, `work_scope`, 7 ключей `conditions`, `chk_offers_price_bounds`).
4. **`parser/batch.py`** — пакетный запуск `extract` (с возобновлением без дублей по `content_hash`) и `normalize` (целиком и порциями `--chunk-size` с замером времени и пиковой памяти, плюс сравнение среднего медиан порций с точной общей медианой).
5. **`parser/diff_snapshots.py`** — сравнение двух снимков (`new`, `changed`, `removed`, `unavailable_page`) и частичный пересчёт статистик только по затронутым группам.
