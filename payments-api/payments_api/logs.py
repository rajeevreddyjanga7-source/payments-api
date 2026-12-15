import json
import logging
import time

logger = logging.getLogger("payments_api")


def log_event(event, **fields):
    """Structured (JSON) log line; always include payment_id to trace a payment end to end."""
    logger.info(json.dumps({"ts": round(time.time(), 3), "event": event, **fields}))
