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

У Tavily нет постраничной выдачи: один запрос возвращает максимум 20 результатов.
Чтобы получить больше, скрипт делает несколько запросов подряд и после каждого
добавляет домены найденных сайтов в exclude_domains, так что следующий запрос
вынужден искать на других сайтах. Одна «страница» = один запрос = 1 кредит
(search_depth=basic).

Важно: это не «следующие результаты в порядке рейтинга», а «ещё 20 сайтов по теме».
Релевантность с каждой страницей падает.

Переменная окружения:
    TAVILY_API_KEY - ключ вида tvly-...

Использование:
```sh
    python tavily_search_table.py "python tutorial" -p 3 -o results.csv
    python tavily_search_table.py "python tutorial" -p 3 --no-keep-undated
```
Зависимости:  
```sh
pip install requests
```