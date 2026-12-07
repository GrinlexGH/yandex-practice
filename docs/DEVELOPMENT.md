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
