#!/usr/bin/env bash
set -euo pipefail

cd /root/agent
PUBLIC_IP="$(curl -4fsSL --max-time 20 https://api.ipify.org || curl -4fsSL --max-time 20 https://ifconfig.me)"
PUBLIC_IP="$(echo "$PUBLIC_IP" | tr -d '[:space:]')"
if ! [[ "$PUBLIC_IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "Не удалось определить внешний IPv4 сервера: $PUBLIC_IP" >&2
  exit 1
fi
DOMAIN="${PUBLIC_IP}.sslip.io"
BASE_URL="https://${DOMAIN}"

mkdir -p caddy data
cat > caddy/Caddyfile <<EOF
${DOMAIN} {
    encode zstd gzip
    @docs path /docs /openapi.json /redoc
    respond @docs 404
    reverse_proxy agent:8000
}
EOF
printf '%s\n' "$BASE_URL" > data/public_base_url.txt
chmod 0644 data/public_base_url.txt

echo "Запускаю бота и HTTPS-шлюз для ${BASE_URL} ..."
docker compose up -d --build

echo "Жду выпуск HTTPS-сертификата и ответ сервера (обычно до 1–2 минут)..."
READY=0
for i in $(seq 1 40); do
  if curl -fsS --max-time 8 "${BASE_URL}/health" >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 3
done

if [[ "$READY" != "1" ]]; then
  echo "HTTPS-шлюз пока не ответил. Последние строки журнала Caddy:" >&2
  docker compose logs --tail 60 caddy >&2 || true
  exit 1
fi

KEY="$(sed -n 's/^AGENT_KEY=//p' .env)"
STATUS="$(curl -fsS --max-time 20 -H "x-api-key: ${KEY}" "${BASE_URL}/memory/status")"
echo "HTTPS работает. Проверка защищённого API: $STATUS"
echo "BASE_URL=$BASE_URL"
echo "Теперь в Telegram-боте отправьте: /connect_kimi"
