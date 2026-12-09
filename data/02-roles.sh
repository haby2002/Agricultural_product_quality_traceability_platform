#!/bin/sh
(
set -eu
case "$LAB_READER_PASSWORD" in
    ''|*[!0123456789abcdef]*) echo "Invalid lab reader password" >&2; exit 1 ;;
esac
configure_role() {
    role="$1"
    supplier_scope="$2"
    mysql --default-character-set=utf8mb4 --protocol=socket -u root -p"$MYSQL_ROOT_PASSWORD" <<SQL
CREATE DATABASE $role CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
CREATE SQL SECURITY DEFINER VIEW $role.suppliers AS
    SELECT supplier_id, name FROM lab_snapshot.suppliers WHERE $supplier_scope;
CREATE SQL SECURITY DEFINER VIEW $role.batches AS
    SELECT batch_id, supplier_id, external_code, category FROM lab_snapshot.batches WHERE $supplier_scope;
CREATE SQL SECURITY DEFINER VIEW $role.inspections AS
    SELECT i.record_id, i.report_id, i.item, i.batch_id, i.inspection_date, i.stage, i.confirmation_status,
           i.result_state, i.decision, i.value_mg_kg
    FROM lab_snapshot.inspections i
    JOIN $role.batches b ON b.batch_id = i.batch_id
    WHERE i.confirmation_status = '已确认';
CREATE USER '$role'@'%' IDENTIFIED BY '$LAB_READER_PASSWORD';
GRANT SELECT ON $role.* TO '$role'@'%';
SQL
}
configure_role lab_s01 "supplier_id = 'S01'"
configure_role lab_course "supplier_id IN ('S01','S02')"
configure_role lab_extended "supplier_id BETWEEN 'S03' AND 'S20'"
)
