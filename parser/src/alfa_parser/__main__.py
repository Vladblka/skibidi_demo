"""CLI парсера."""
from __future__ import annotations

import argparse
import logging
import time
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

from .config import load_settings, load_sources
from .http import HttpFetcher
from .runner import run_once
from .sink import BackendSink
from .state import SeenStore

logger = logging.getLogger("alfa_parser")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="alfa-parser",
        description="Сбор новостей из RSS и отправка во внутренний API backend.",
    )
    parser.add_argument(
        "--loop",
        action="store_true",
        help="работать постоянно (по умолчанию выполняется один цикл)",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=None,
        help="пауза между циклами в секундах (по умолчанию PARSER_INTERVAL_SECONDS или 900)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="только собрать и показать новости, не отправлять в backend",
    )
    parser.add_argument(
        "--no-fulltext",
        action="store_true",
        help="не докачивать полный текст статей (быстрее, только анонсы из RSS)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="путь к sources.toml (по умолчанию config/sources.toml)",
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # httpx логирует каждый запрос на INFO — для цикла раз в 15 минут это шум.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    settings = load_settings()
    if args.no_fulltext:
        settings = replace(settings, fulltext=False)
    sources_path = args.config or settings.sources_path
    interval_seconds = (
        args.interval if args.interval is not None else settings.interval_seconds
    )

    try:
        sources = load_sources(sources_path)
    except (OSError, ValueError) as exc:
        logger.error("cannot load sources: %s", exc)
        return 2

    if not sources:
        logger.error("no enabled sources in %s", sources_path)
        return 2

    if not args.dry_run and not settings.service_token:
        logger.error("ML_SERVICE_TOKEN is not set")
        return 2

    with ExitStack() as stack:
        store = stack.enter_context(SeenStore(settings.state_path))
        fetcher = stack.enter_context(HttpFetcher(settings.timeout))
        sink = None
        if not args.dry_run:
            sink = stack.enter_context(
                BackendSink(
                    settings.backend_url,
                    settings.service_token,
                    batch_size=settings.batch_size,
                    timeout=settings.timeout,
                )
            )

        try:
            while True:
                stats = run_once(
                    settings, sources, store, fetcher, sink, dry_run=args.dry_run
                )
                if not args.loop:
                    return 1 if stats.failed else 0
                time.sleep(interval_seconds)
        except KeyboardInterrupt:
            logger.info("stopped by user")
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
