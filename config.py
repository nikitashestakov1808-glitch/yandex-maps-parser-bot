import os

BOT_TOKEN: str = os.getenv("BOT_TOKEN", "8997383905:AAHW5boZWNaa1mieiiW5PNQ6FtmQB9JiQUw")
ADMIN_ID: int = int(os.getenv("ADMIN_ID", "5733031511"))
PROXY_URL: str | None = os.getenv("PROXY_URL") or None

STATE_FILE: str = "state.json"
OUTPUT_DIR: str = "exports"

# Задержки между запросами/городами (сек), чтобы реже ловить капчу
MIN_DELAY: float = 1.2
MAX_DELAY: float = 2.6
REQUEST_TIMEOUT: int = 20
