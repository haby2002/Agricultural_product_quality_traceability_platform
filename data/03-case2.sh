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
SQL
)

