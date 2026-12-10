#!/bin/sh
# Prepares the database and the owner account, then starts the app.
set -e
python -m eia init-db
if [ -n "$EIA_OWNER_PASSWORD" ]; then
  EIA_OWNER_PW_TMP="$EIA_OWNER_PASSWORD" python -m eia create-user "${EIA_OWNER_USERNAME:-owner}" --role owner --password-env EIA_OWNER_PW_TMP --if-missing
else
  python -m eia create-user "${EIA_OWNER_USERNAME:-owner}" --role owner --generate-to /data/owner-password.txt --if-missing
fi
if [ "$EIA_LOAD_SAMPLE" = "1" ]; then
  python -m eia load-sample >/dev/null 2>&1 || true
fi
exec "$@"
