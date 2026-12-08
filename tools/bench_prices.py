"""Замер производительности запросов приложения на синтетических данных.

Создаёт отдельную схему (по умолчанию bench), применяет sql/001 и sql/002,
заполняет наблюдения и измеряет типовые запросы: историю цен с фильтрами,
сравнение min/max/avg и журнал аудита. Рабочие таблицы public не затрагиваются.

Запуск:
    python tools/bench_prices.py --rows 10000 --rows 100000 [--schema bench] [--explain]
Строка подключения: переменная окружения BENCH_DSN
(по умолчанию host=127.0.0.1 dbname=komi_prices user=komi_user).
"""
from __future__ import annotations

import argparse
import os
import statistics
import time
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
DSN = os.environ.get("BENCH_DSN", "host=127.0.0.1 dbname=komi_prices user=komi_user")

QUERIES = {
    "История цен: товар + период (ORDER BY дата, LIMIT 500)": """
        SELECT o.price_id, p.name, s.name, d.name, per.label, o.price_value, o.observed_at
        FROM price_observation o
        JOIN product p ON p.product_id = o.product_id
        JOIN store s ON s.store_id = o.store_id
        JOIN district d ON d.district_id = s.district_id
        JOIN period per ON per.period_id = o.period_id
        WHERE o.product_id = %(product)s
          AND per.date_to >= %(d1)s AND per.date_from <= %(d2)s
        ORDER BY o.observed_at DESC
        LIMIT 500""",
    "Сравнение цен: min/max/avg по товару и району за период": """
        SELECT p.name, s.name, d.name, min(o.price_value), max(o.price_value),
               avg(o.price_value), count(*)
        FROM price_observation o
        JOIN product p ON p.product_id = o.product_id
        JOIN store s ON s.store_id = o.store_id
        JOIN district d ON d.district_id = s.district_id
        JOIN period per ON per.period_id = o.period_id
        WHERE per.date_to >= %(d1)s AND per.date_from <= %(d2)s
          AND s.district_id = %(district)s
        GROUP BY p.name, s.name, d.name""",
    "Поиск товара по названию (ILIKE)": """
        SELECT o.price_id, p.name, s.name, o.price_value
        FROM price_observation o
        JOIN product p ON p.product_id = o.product_id
        JOIN store s ON s.store_id = o.store_id
        WHERE p.name ILIKE %(term)s
        ORDER BY o.observed_at DESC
        LIMIT 500""",
    "Журнал аудита: пользователь и период дат": """
        SELECT audit_id, user_id, entity_name, action_type, created_at
        FROM audit_log
        WHERE user_id = %(user)s AND created_at >= %(ts1)s AND created_at < %(ts2)s
        ORDER BY created_at DESC
        LIMIT 500""",
}


def params(rows: int) -> dict:
    return {"product": 1, "d1": "2026-09-01", "d2": "2026-10-31", "district": 1,
            "term": "%моло%", "user": 1, "ts1": "2026-09-01", "ts2": "2026-11-01"}


def setup(conn, schema: str, rows: int) -> None:
    conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    conn.execute(f"CREATE SCHEMA {schema}")
    conn.execute(f"SET search_path TO {schema}")
    base = ROOT / "sql"
    conn.execute((base / "001_initial_schema.sql").read_text(encoding="utf-8"))
    conn.execute((base / "002_demo_reference_data.sql").read_text(encoding="utf-8"))
    # магазины и периоды: 300 магазинов, 80 периодов (месяцы и недели)
    conn.execute("""
        INSERT INTO store (district_id, source_id, name, address, is_active)
        SELECT (g % 4) + 1, (SELECT min(source_id) FROM data_source WHERE source_type = 'manual'),
               'Магазин ' || g, 'Адрес ' || g, TRUE
        FROM generate_series(1, 300) g""")
    conn.execute("""
        INSERT INTO period (period_type, date_from, date_to, label)
        SELECT 'week', dd, dd + 6, 'Неделя ' || dd::text
        FROM (SELECT g::date AS dd FROM generate_series(
                  '2025-06-02'::date, '2026-11-01'::date, interval '7 days') g) s""")
    conn.execute("""
        WITH ids AS (
            SELECT (SELECT array_agg(product_id ORDER BY product_id) FROM product) AS p,
                   (SELECT array_agg(store_id ORDER BY store_id) FROM store) AS s,
                   (SELECT array_agg(period_id ORDER BY period_id) FROM period) AS per,
                   (SELECT array_agg(source_id ORDER BY source_id) FROM data_source WHERE source_type = 'manual') AS src
        )
        INSERT INTO price_observation (product_id, store_id, period_id, source_id, price_value,
                                       currency, is_promotional, observed_at)
        SELECT ids.p[(g %% array_length(ids.p, 1)) + 1],
               ids.s[(g %% array_length(ids.s, 1)) + 1],
               ids.per[(g %% array_length(ids.per, 1)) + 1],
               ids.src[1],
               round((random() * 900 + 20)::numeric, 2), 'RUB', FALSE,
               timestamp '2025-06-01' + (g %% 500) * interval '1 day'
        FROM ids, generate_series(1, %s) g
        ON CONFLICT DO NOTHING""", (rows,))
    uid = conn.execute("""
        INSERT INTO user_account (login, password_hash, full_name, is_active)
        VALUES ('bench_user', 'bench-hash-0000', 'Замер', TRUE) RETURNING user_id""").fetchone()[0]
    conn.execute("""
        INSERT INTO audit_log (user_id, entity_name, entity_id, action_type, new_data, created_at)
        SELECT %s, 'price_observation', g, 'insert', '{}'::jsonb,
               timestamp '2025-06-01' + (g %% 500) * interval '1 day'
        FROM generate_series(1, %s) g""", (uid, rows))
    conn.execute("ANALYZE")


def timed(conn, sql: str, values: dict, runs: int = 5) -> float:
    times = []
    for _ in range(runs):
        t0 = time.perf_counter()
        conn.execute(sql, values).fetchall()
        times.append((time.perf_counter() - t0) * 1000)
    return statistics.median(times)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, action="append", required=True)
    ap.add_argument("--schema", default="bench")
    ap.add_argument("--explain", action="store_true", help="печатать план для последнего набора")
    ap.add_argument("--with-004", action="store_true", help="применить sql/004_indexes.sql перед замером")
    args = ap.parse_args()
    for rows in args.rows:
        with psycopg.connect(DSN, autocommit=True) as conn:
            setup(conn, args.schema, rows)
            conn.execute(f"SET search_path TO {args.schema}")
            label = "с индексами 004" if args.with_004 else "без индексов 004"
            if args.with_004:
                conn.execute((ROOT / "sql" / "004_indexes.sql").read_text(encoding="utf-8"))
                conn.execute("ANALYZE")
            print(f"\n=== наблюдений: {rows}, {label} (медиана 5 запусков, мс) ===")
            for name, sql in QUERIES.items():
                ms = timed(conn, sql, params(rows))
                flag = "OK" if ms <= (1000 if rows <= 10000 else 200) else "ДОЛГО"
                print(f"{ms:9.1f}  {flag:5}  {name}")
                if args.explain and rows == args.rows[-1]:
                    plan = conn.execute("EXPLAIN (ANALYZE, BUFFERS) " + sql, params(rows)).fetchall()
                    print("\n".join("     " + r[0] for r in plan[:12]))
            conn.execute(f"DROP SCHEMA {args.schema} CASCADE")


if __name__ == "__main__":
    main()
