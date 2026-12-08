"""Placeholder worker. Week 2 replaces this with Redis Streams consumers."""

import logging
import time

from core.clients import get_redis

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("worker")


def main() -> None:
    client = get_redis()
    while True:
        try:
            client.ping()
            log.info("worker alive, redis ok")
        except Exception as exc:
            log.warning("redis not reachable: %s", exc)
        time.sleep(30)


if __name__ == "__main__":
    main()
