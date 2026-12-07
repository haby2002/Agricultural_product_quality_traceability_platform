#!/bin/sh
set -eu
cd "$(dirname "$0")"

random_hex() {
    od -An -N24 -tx1 /dev/urandom | tr -d ' \n'
}

if [ ! -f .env ]; then
    root_password=$(random_hex)
    reader_password=$(random_hex)
    (
        umask 077
        sed -e "s/^MYSQL_ROOT_PASSWORD=$/MYSQL_ROOT_PASSWORD=$root_password/" \
            -e "s/^LAB_READER_PASSWORD=$/LAB_READER_PASSWORD=$reader_password/" \
            .env.example > .env
    )
fi

if ! grep -q '^LAB_VECTOR_PASSWORD=.' .env; then
    vector_password=$(random_hex)
    (umask 077; printf '\nLAB_VECTOR_PASSWORD=%s\n' "$vector_password" >> .env)
fi

docker compose up -d --wait mysql
docker compose exec -T mysql sh -s < data/03-case2.sh
docker compose up -d --build --wait
docker compose ps
