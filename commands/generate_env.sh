#!/bin/bash

# Creates .env and docker/nginx/.env from the sample files and replaces every
# password and secret key with a random value. Existing files are kept as they are,
# so running the script again never changes credentials of a running deployment.
#
# Optional variables:
#   API_USER, API_PASSWORD - login for Basic Auth on /docs, /redoc and /openapi.json

set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

random_secret() {
    openssl rand -hex 16
}

set_value() {
    # set_value FILE KEY VALUE: replace the line KEY=... or append it
    local file="$1" key="$2" value="$3"
    if grep -q "^${key}=" "$file"; then
        sed -i "s|^${key}=.*|${key}=${value}|" "$file"
    else
        echo "${key}=${value}" >> "$file"
    fi
}

copy_sample() {
    # copy_sample SAMPLE TARGET: copy and make sure the file ends with a newline
    cp "$1" "$2"
    if [ -n "$(tail -c 1 "$2")" ]; then
        echo >> "$2"
    fi
    chmod 600 "$2"
}

if [ -f .env ]; then
    echo ".env already exists, keeping it."
else
    copy_sample .env.sample .env

    mongo_user="$(grep '^MONGO_INITDB_ROOT_USERNAME=' .env | cut -d '=' -f 2)"
    mongo_password="$(random_secret)"

    set_value .env POSTGRES_PASSWORD "$(random_secret)"
    set_value .env PGADMIN_DEFAULT_PASSWORD "$(random_secret)"
    set_value .env SECRET_KEY_ACCESS "$(random_secret)$(random_secret)"
    set_value .env SECRET_KEY_REFRESH "$(random_secret)$(random_secret)"
    set_value .env MAILHOG_PASSWORD "$(random_secret)"
    set_value .env MINIO_ROOT_PASSWORD "$(random_secret)"
    set_value .env MONGO_INITDB_ROOT_PASSWORD "$mongo_password"
    set_value .env ME_CONFIG_MONGODB_ADMINPASSWORD "$mongo_password"
    set_value .env ME_CONFIG_MONGODB_URL "mongodb://${mongo_user}:${mongo_password}@mongodb:27017/"
    set_value .env ME_CONFIG_BASICAUTH_PASSWORD "$(random_secret)"

    echo "Created .env with random secrets."
fi

if [ -f docker/nginx/.env ]; then
    echo "docker/nginx/.env already exists, keeping it."
else
    copy_sample docker/nginx/.env.sample docker/nginx/.env

    set_value docker/nginx/.env API_USER "${API_USER:-mate_user}"
    set_value docker/nginx/.env API_PASSWORD "${API_PASSWORD:-$(random_secret)}"

    echo "Created docker/nginx/.env (Basic Auth login for the API docs)."
fi
