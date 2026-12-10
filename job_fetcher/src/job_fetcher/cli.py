import argparse
import logging
import os
import sys
from collections.abc import Callable, Mapping
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from uuid import uuid4

from .adapters import AdapterRegistry
from .api_client import JobImportClient
from .config import ConfigurationError, FetcherConfig, load_config_json
from .logging_utils import configure_logging, log_event
from .models import RunSummary
from .report import write_report
from .retry import write_retry_config
from .runner import JobFetcher


def build_adapter_registry(
    adapter_directory: Path | None = None,
) -> AdapterRegistry:
    registry = AdapterRegistry()
    if adapter_directory is None:
        adapter_directory = Path(__file__).resolve().parents[2] / "adapters"
    if not adapter_directory.is_dir():
        return registry

    for path in sorted(adapter_directory.glob("*.py")):
        if path.name.startswith("_"):
            continue
        module_name = f"_job_fetcher_adapter_{path.stem}"
        spec = spec_from_file_location(module_name, path)
        if spec is None or spec.loader is None:
            raise ConfigurationError(f"Cannot load local adapter module {path.name!r}.")
        module = module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except (ImportError, OSError, SyntaxError) as error:
            raise ConfigurationError(
                f"Cannot import local adapter module {path.name!r}: {error}"
            ) from error

        register = getattr(module, "register", None)
        if not callable(register):
            raise ConfigurationError(
                f"Local adapter module {path.name!r} must define register(registry)."
            )
        register(registry)
    return registry


def run_config(
    config: FetcherConfig,
    *,
    environment: Mapping[str, str] | None = None,
    adapters: AdapterRegistry | None = None,
    logger: logging.Logger | None = None,
    run_id: str | None = None,
) -> RunSummary:
    if environment is None:
        environment = os.environ
    logger = logger or configure_logging()
    api_client = JobImportClient.from_environment(dict(environment))
    runner = JobFetcher(
        config,
        adapters or build_adapter_registry(),
        api_client,
        logger,
        run_id=run_id,
    )
    return runner.run()


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m job_fetcher",
        description=(
            "Fetch job postings using a JSON configuration and submit matches to "
            "the job-import API."
        ),
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        metavar="PATH",
        help=(
            "Optional. Read the JSON configuration from PATH, such as a retry "
            "file. Without it, the configuration is read from standard input."
        ),
    )
    parser.add_argument(
        "--report-dir",
        type=Path,
        default=None,
        metavar="DIR",
        help=(
            "Optional. Write an HTML run report to DIR, named "
            "next-role-job-fetcher_YYMMDD-HHMMSS.html. DIR is created if needed."
        ),
    )
    parser.add_argument(
        "--retry-dir",
        type=Path,
        default=None,
        metavar="DIR",
        help=(
            "Optional. Write a retry configuration to DIR, named "
            "next-role-job-fetcher-retry_YYMMDD-HHMMSS.json, listing the sites "
            "that failed with a rate limit, server or network error. It lists "
            "no companies when nothing needs a retry. Pass it to --config for a "
            "later run. DIR is created if needed; existing files are kept."
        ),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    logger = configure_logging()
    run_id = str(uuid4())
    try:
        config = load_config_json(_read_config(arguments.config))
    except ConfigurationError as error:
        log_event(
            logger,
            logging.ERROR,
            "configuration_failed",
            run_id=run_id,
            error=str(error),
        )
        return 2
    try:
        summary = run_config(config, logger=logger, run_id=run_id)
    except ConfigurationError as error:
        log_event(
            logger,
            logging.ERROR,
            "startup_failed",
            run_id=run_id,
            error=str(error),
        )
        return 2
    exit_code = summary.exit_code
    if arguments.report_dir is not None:
        exit_code = _write_output(
            logger,
            run_id,
            "report",
            arguments.report_dir,
            lambda: write_report(arguments.report_dir, summary),
            exit_code,
        )
    if arguments.retry_dir is not None:
        exit_code = _write_output(
            logger,
            run_id,
            "retry_config",
            arguments.retry_dir,
            lambda: write_retry_config(arguments.retry_dir, summary),
            exit_code,
        )
    return exit_code


def _read_config(path: Path | None) -> str:
    if path is None:
        return sys.stdin.read()
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigurationError(f"Cannot read config file {str(path)!r}: {error}")


def _write_output(
    logger: logging.Logger,
    run_id: str,
    kind: str,
    directory: Path,
    write: Callable[[], Path],
    exit_code: int,
) -> int:
    """Write one output file, logging the result; a failure fails the run."""
    try:
        path = write()
    except OSError as error:
        log_event(
            logger,
            logging.ERROR,
            f"{kind}_failed",
            run_id=run_id,
            directory=str(directory),
            error=str(error),
        )
        return exit_code or 1
    log_event(logger, logging.INFO, f"{kind}_written", run_id=run_id, path=str(path))
    return exit_code
