-- Откат 009: возвращает product_id в parameters (берётся первый товар отчёта) и удаляет связующую таблицу.
UPDATE report SET parameters = parameters || jsonb_build_object('product_id', sub.product_id)
FROM (SELECT report_id, min(product_id) AS product_id FROM report_product GROUP BY report_id) AS sub
WHERE report.report_id = sub.report_id;
DROP INDEX IF EXISTS idx_report_product_product_id;
DROP TABLE IF EXISTS report_product;
