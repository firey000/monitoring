# Производительность запросов

Замер: `tools/bench_prices.py`. Скрипт создаёт отдельную схему `bench`, заполняет её синтетическими наблюдениями
(10 000 и 100 000), измеряет типовые запросы приложения (медиана 5 запусков) и удаляет схему. Рабочие таблицы `public` не меняются.

Запуск:
```
BENCH_DSN="host=127.0.0.1 dbname=komi_prices user=komi_user password=..." python tools/bench_prices.py --rows 10000 --rows 100000
python tools/bench_prices.py --rows 100000 --with-004 --explain
```

## Результаты

Требования SRS: REC 2.9 — 10 000 записей до 1 с; 100 000 записей до 200 мс при индексах.

| Запрос | 10 000, без 004 | 10 000, с 004 | 100 000, без 004 | 100 000, с 004 |
|---|---|---|---|---|
| История цен: товар + период, ORDER BY дата, LIMIT 500 | 2,4 мс | 2,0 мс | 6,6 мс | 3,6 мс |
| Сравнение min/max/avg по товару и району за период | 2,7 мс | 2,4 мс | 11,9 мс | 11,4 мс |
| Поиск товара по названию (ILIKE) | 1,9 мс | 1,7 мс | 2,2 мс | 2,3 мс |
| Журнал аудита: пользователь и период дат | 0,9 мс | 0,7 мс | 0,9 мс | 0,9 мс |

Все запросы укладываются в требования. Замеры выполнены на машине разработчика, не на ВМ. На ВМ значения будут другими, их нужно повторить там.

## План запроса (100 000 наблюдений, с индексами 004)

Запрос «История цен» после добавления `idx_price_observation_product_observed (product_id, observed_at DESC)`:

```
Limit  (cost=0.74..944.54 rows=500 width=105) (actual time=0.028..2.542 rows=500 loops=1)
  Buffers: shared hit=3914
  ->  Nested Loop ...
        ->  Index Scan using idx_price_observation_product_observed on price_observation o
              Index Cond: (product_id = '1'::smallint)
              (actual time=0.006..0.896 rows=3168 loops=1)
```

До добавления составного индекса тот же запрос шёл по индексу дат и отбрасывал строки других товаров:
`Index Scan Backward using idx_price_observation_observed_at ... Filter: (product_id = 1)`,
16 789 буферов против 3 914 после. Время 6,6 мс против 3,6 мс.

## Миграция 004

`sql/004_indexes.sql` добавляет индексы:
- на внешние ключи без индекса: `audit_log.user_id`, `import_batch.source_id`, `import_batch.user_id`,
  `price_observation.import_batch_id`, `report.period_id`, `report.user_id`, `user_role.role_id`;
- составные: `(product_id, observed_at DESC)` для истории цен, `(user_id, created_at)` для журнала аудита;
- `import_batch.status` для фильтра по состоянию пакета.

Миграция только добавляет индексы, данные не меняет, повторный запуск безопасен.

## Что ещё не измерено

- Время запуска клиента (REC 5.9: до 3 с) и потребление памяти (до 500 МБ).
- Импорт 100 000 строк CSV (REC 5.9: до 200 мс). Для импорта это отдельный замер, он будет добавлен.
