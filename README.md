## Разработка:

[Документация](./docs/DEVELOPMENT.md)

## Архитектура:

[Документация](./docs/ARCHITECTURE.md)

## Запуск

### Установка зависимостей

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
sudo apt install -y docker.io docker-compose-v2
sudo usermod -aG docker $USER
sudo curl -fsSL -o /usr/local/bin/dbmate https://github.com/amacneil/dbmate/releases/latest/download/dbmate-linux-amd64
sudo chmod +x /usr/local/bin/dbmate
curl -fsSL https://ollama.com/install.sh | sh
ollama pull qwen3.5:4b-q4_K_M
```

### Заполнение базы источников

Для работы необходимо заполнить таблицу data/sources_spb.csv
К несчастью, это необходимо сделать вручную, однако в помощь есть sites_searcher. Он заполнит промежуточную таблицу с ссылками по вашему запросу

```bash
uv run python -m sites_searcher.tavily_search_table "python tutorial" -m both -p 6 -o all.csv
```
В данном примере выбрано p = 6, то есть 6*20 - 120 ссылок.


### Полный прогон pipeline-а, заполнение базы данных и сбор аналитики

```bash
P="uv run python -m pipeline.cli"
$P snapshot create snap_1
$P discover-csv data/sources_spb.csv --city "Санкт-Петербург"
$P fetch --snapshot snap_1
$P select --snapshot snap_1
$P extract --snapshot snap_1
$P normalize --snapshot snap_1
$P snapshot finish snap_1
$P analyze --snapshot snap_1 --out data/exports
```

### Построение Эталона
Для проверки данных, полученных в ходе pipeline-а можно сверить их с вручную заполненными данными: 
заполнить data/etalon/etalon_blind.csv и etalon_recall.csv 

```bash
E="uv run python -m analytics.etalon"
$E sample data/exports/offers_snap1_v1.csv
$E evaluate --offers data/exports/offers_snap1_v1.csv
$E scenario data/exports/offers_snap1_v1.csv --operation thermal_paste_replacement
```

### Сравнение двух снимков

```bash
$P diff --old snap_1 --new snap_2 -o data/reports/diff.json
```

### Построение итогового дашборда
```bash
uv run python src/analytics/build_dashboard.py --data_folder data -o rc/analytics/dashboard.html
```

## Команда разработки

**Румянцев Владислав** - разработка базы данных, её структуры и интерфейсов

**Рыжков Артём** - разработка модулей selector, parser и pipeline

**Селин Андрей** - разработка модулей sites_searcher и price_arbiter, вклад в разработку selector

**Темирбеков Максим** - разработка модулей selector, parser, normalizer и pipeline

**Цыганкова Мария** - разработка модуля site_searcher, аналитика результатов и построение дашборта, модуль etalon
