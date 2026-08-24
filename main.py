import logging

from arbit.config import load_settings
from arbit.scanner import scan_job
from arbit.telegram_bot import build_application

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)

log = logging.getLogger(__name__)


def main() -> None:
    settings = load_settings()
    application = build_application(settings)
    application.job_queue.run_repeating(scan_job, interval=settings.poll_interval_seconds, first=5)

    log.info(
        "Бот запущен: DEX=%s, порог=%.1f%%, интервал=%sс",
        ", ".join(settings.dexes),
        settings.min_profit_pct,
        settings.poll_interval_seconds,
    )
    application.run_polling(allowed_updates=[])


if __name__ == "__main__":
    main()
