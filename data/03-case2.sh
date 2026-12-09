#!/bin/sh
(
set -eu
case "$LAB_READER_PASSWORD" in
    ''|*[!0123456789abcdef]*) echo "Invalid lab reader password" >&2; exit 1 ;;
esac
association_password=$(printf '%s' "case2:$LAB_READER_PASSWORD" | sha256sum | cut -d ' ' -f 1)
export MYSQL_PWD="$MYSQL_ROOT_PASSWORD"
mysql --protocol=socket -u root --default-character-set=utf8mb4 < /opt/trace/03-case2.sql
mysql --protocol=socket -u root <<SQL
CREATE USER IF NOT EXISTS 'lab_case2'@'%' IDENTIFIED BY '$association_password';
GRANT SELECT ON lab_case2.sources TO 'lab_case2'@'%';
GRANT SELECT ON lab_case2.paragraphs TO 'lab_case2'@'%';
GRANT SELECT, INSERT, UPDATE ON lab_case2.associations TO 'lab_case2'@'%';
GRANT SELECT, INSERT, UPDATE ON lab_case2.reviews TO 'lab_case2'@'%';
GRANT SELECT, INSERT, UPDATE ON lab_case2.extractions TO 'lab_case2'@'%';
SQL
for role in lab_s01 lab_course lab_extended; do
mysql --default-character-set=utf8mb4 --protocol=socket -u root <<SQL
CREATE OR REPLACE SQL SECURITY DEFINER VIEW $role.inspections AS
    SELECT i.record_id, i.report_id, i.item, i.batch_id, i.inspection_date, i.stage,
           i.confirmation_status, i.result_state, i.decision, i.value_mg_kg
    FROM lab_snapshot.inspections i JOIN $role.batches b ON b.batch_id=i.batch_id
    WHERE i.confirmation_status='已确认';
SQL
done
)

