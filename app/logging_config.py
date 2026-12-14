import logging
import re
from pathlib import Path


class PrivacyFilter(logging.Filter):
    """Маскирует токен бота и длинные числовые идентификаторы в логах."""

    def filter(self, record: logging.LogRecord) -> bool:
        text = record.getMessage()
        text = re.sub(r"\d{7,}", "[id]", text)
        text = re.sub(r"\d{8,}:[A-Za-z0-9_-]{20,}", "[secret]", text)
        record.msg, record.args = text, ()
        return True


def configure_logging(level: str) -> None:
    Path("logs").mkdir(exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    privacy = PrivacyFilter()
    handlers: list[logging.Handler] = [logging.StreamHandler(), logging.FileHandler("logs/viralclub.log", encoding="utf-8")]
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(privacy)
    logging.basicConfig(level=level, handlers=handlers, force=True)
