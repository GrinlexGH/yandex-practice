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