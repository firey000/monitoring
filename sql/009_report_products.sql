-- 009: товары отчёта вынесены из JSON-поля report.parameters в промежуточную таблицу report_product (M:N, 2.2 и 2.4 REC).
-- Одному отчёту может соответствовать несколько товаров; один товар может входить во многие отчёты.

CREATE TABLE report_product (
    report_id BIGINT NOT NULL REFERENCES report(report_id) ON DELETE CASCADE,
    product_id BIGINT NOT NULL REFERENCES product(product_id) ON DELETE RESTRICT,
    PRIMARY KEY (report_id, product_id)
);
CREATE INDEX idx_report_product_product_id ON report_product (product_id);

INSERT INTO report_product (report_id, product_id)
SELECT report_id, (parameters->>'product_id')::bigint
FROM report
WHERE parameters ? 'product_id' AND parameters->>'product_id' IS NOT NULL;

UPDATE report SET parameters = parameters - 'product_id' WHERE parameters ? 'product_id';
