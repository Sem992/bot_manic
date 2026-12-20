import asyncio
import sys

from bot.config import ConfigError
from bot.main import main

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except ConfigError as e:
        print(f"Ошибка настройки: {e}", file=sys.stderr)
        sys.exit(1)
    except (KeyboardInterrupt, SystemExit):
        pass
