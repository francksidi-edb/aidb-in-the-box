#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

PROFILE_URL="https://www.enterprisedb.com/accounts/profile"

ask_token() {
	echo "An EDB Repos 2.0 token is required to build the image."
	read -p "Press enter to open a new browser window and log in to $PROFILE_URL to get the \"Repos 2.0 token\"..."
	open "$PROFILE_URL" || xdg-open "$PROFILE_URL" || true

	read -r -s -p "Paste your token: " EDB_TOKEN
	echo ""
	if [ -z "$EDB_TOKEN" ]; then
		echo "No token entered. Exiting." >&2
		exit 1
	fi
	export EDB_TOKEN
}

if ! docker info >/dev/null 2>&1; then
	echo "Docker isn't running. Start Docker Desktop (or Rancher Desktop) and try again." >&2
	exit 1
fi

if [ -z "$EDB_TOKEN" ]; then
	ask_token
fi

docker compose down --volumes --remove-orphans
docker compose build --no-cache --pull
docker compose up -d

# Wait for the healthcheck in docker-compose.yml: the app answers and reaches the database.
echo "Waiting for AI in the Box to start (the first start takes a few minutes)..."
container="$(docker compose ps -q pg)"
for _ in $(seq 1 180); do   # 15 minutes
	case "$(docker inspect -f '{{.State.Status}} {{.State.Health.Status}}' "$container")" in
		"running healthy") break ;;
		running*) sleep 5 ;;
		*) echo "The container stopped. See: docker compose logs pg" >&2; exit 1 ;;
	esac
done
if [ "$(docker inspect -f '{{.State.Health.Status}}' "$container")" != healthy ]; then
	echo "AI in the Box did not start within 15 minutes. See: docker compose logs pg" >&2
	exit 1
fi

echo ""
echo "AI in the Box: http://localhost:8650"
echo "Jupyter:       open it from Run it in the app (it needs the token the app adds)"

open http://localhost:8650 || xdg-open http://localhost:8650 || true

