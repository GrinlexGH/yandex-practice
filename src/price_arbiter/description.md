# Получение и сортировка цен из базы данных

Файл "stream_top_offers.py". Потоковое чтение offers и отбор топ-N по цене без загрузки всей таблицы.
Запуск из корня проекта:
    python stream_top_offers.py --price-type exact --top 500
    python stream_top_offers.py --price-type exact --top 500 --cheapest

# Стастистика по группам

Файл "group_stats.py". Статистика цен по группе сопоставимых предложений.

Для группы предложений одного типа цены считает:
число предложений, число независимых компаний, минимум, p25, медиану, p75, максимум.

Ключевые функции:
    percentile(sorted_values, q) - процентиль с линейной интерполяцией
    group_stats(offers, company_of) - статистика одной группы
    stats_by_group(offers, group_key, company_of) - статистика по всем группам
    load_company_keys() - словарь source_id $\to$ компания (с учётом company_group)