-- Optional demonstration data. The stores and prices below are synthetic,
-- created only for a classroom demonstration; they are not market research.
BEGIN;

INSERT INTO role (name, description) VALUES
    ('administrator', 'Полный доступ к системе'),
    ('operator', 'Импорт и редактирование цен'),
    ('analyst', 'Сравнение цен и отчёты'),
    ('viewer', 'Просмотр данных')
ON CONFLICT (name) DO NOTHING;

INSERT INTO data_source (name, source_type, base_url) VALUES
    ('Открытые данные Росстата', 'rosstat', 'https://rosstat.gov.ru'),
    ('Каталог магазинов 2ГИС', 'gis', 'https://2gis.ru'),
    ('Учебный импорт CSV', 'manual', NULL)
ON CONFLICT (name) DO NOTHING;

INSERT INTO district (name, district_type, code) VALUES
    ('Сыктывкар', 'городской округ', 'RU-KO-SYK'),
    ('Ухта', 'городской округ', 'RU-KO-UHT'),
    ('Воркута', 'городской округ', 'RU-KO-VOR'),
    ('Печора', 'муниципальный район', 'RU-KO-PEC')
ON CONFLICT DO NOTHING;

INSERT INTO product (name, category, unit, rosstat_code) VALUES
    ('Молоко 2,5%', 'Молочная продукция', 'л', 'DEMO-MILK-25'),
    ('Хлеб пшеничный', 'Хлебобулочные изделия', 'шт.', 'DEMO-BREAD-W'),
    ('Картофель', 'Овощи', 'кг', 'DEMO-POTATO'),
    ('Масло подсолнечное', 'Бакалея', 'л', 'DEMO-OIL-S'),
    ('Яйцо куриное, 10 шт.', 'Яйцепродукты', 'упак.', 'DEMO-EGG-10')
ON CONFLICT DO NOTHING;

INSERT INTO period (period_type, date_from, date_to, label) VALUES
    ('week', DATE '2026-09-01', DATE '2026-09-07', '1-я неделя сентября 2026'),
    ('week', DATE '2026-09-08', DATE '2026-09-14', '2-я неделя сентября 2026'),
    ('month', DATE '2026-09-01', DATE '2026-09-30', 'Сентябрь 2026')
ON CONFLICT DO NOTHING;

INSERT INTO store
    (district_id, source_id, name, address, latitude, longitude, external_id)
SELECT district.district_id, source.source_id, demo.name, demo.address,
       demo.latitude, demo.longitude, demo.external_id
FROM (VALUES
    ('Сыктывкар', 'Учебный магазин №1', 'г. Сыктывкар, демонстрационный адрес',
        61.668800::numeric, 50.835700::numeric, 'DEMO-SYK-001'),
    ('Ухта', 'Учебный магазин №2', 'г. Ухта, демонстрационный адрес',
        63.555000::numeric, 53.695000::numeric, 'DEMO-UHT-001')
) AS demo(district_name, name, address, latitude, longitude, external_id)
JOIN district ON district.name = demo.district_name
JOIN data_source AS source ON source.name = 'Каталог магазинов 2ГИС'
ON CONFLICT DO NOTHING;

INSERT INTO price_observation
    (product_id, store_id, period_id, source_id, price_value, currency,
     is_promotional, observed_at)
SELECT product.product_id, store.store_id, period.period_id, source.source_id,
       demo.price_value, 'RUB', demo.is_promotional, demo.observed_at
FROM (VALUES
    ('Молоко 2,5%', 'Учебный магазин №1', '1-я неделя сентября 2026',
        89.90::numeric, FALSE, TIMESTAMP '2026-09-03 10:00:00'),
    ('Молоко 2,5%', 'Учебный магазин №2', '1-я неделя сентября 2026',
        94.50::numeric, TRUE, TIMESTAMP '2026-09-03 10:10:00'),
    ('Хлеб пшеничный', 'Учебный магазин №1', '2-я неделя сентября 2026',
        62.00::numeric, FALSE, TIMESTAMP '2026-09-10 11:00:00'),
    ('Картофель', 'Учебный магазин №2', '2-я неделя сентября 2026',
        78.40::numeric, FALSE, TIMESTAMP '2026-09-10 12:00:00')
) AS demo(product_name, store_name, period_label, price_value,
          is_promotional, observed_at)
JOIN product ON product.name = demo.product_name
JOIN store ON store.name = demo.store_name
JOIN period ON period.label = demo.period_label
JOIN data_source AS source ON source.name = 'Учебный импорт CSV'
ON CONFLICT DO NOTHING;

COMMIT;