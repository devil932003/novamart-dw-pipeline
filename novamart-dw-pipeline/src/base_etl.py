"""Abstract base class defining the contract for all NovaMart ETL jobs."""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from src.db_manager import DatabaseManager, ETLException

logger = logging.getLogger(__name__)


@dataclass
class ETLMetrics:
    """Tracks structured execution metrics for a single ETL job run."""

    job_name: str
    rows_extracted: int = 0
    rows_cleaned: int = 0
    rows_loaded: int = 0
    duplicates_removed: int = 0
    invalid_records: int = 0
    scd_inserted: int = 0
    scd_updated: int = 0
    errors: list[str] = field(default_factory=list)
    duration_seconds: float = 0.0
    status: str = "PENDING"

    def to_dict(self) -> dict[str, Any]:
        """Serialize metrics to a dictionary for structured logging and reporting."""
        return {
            "job_name": self.job_name,
            "status": self.status,
            "rows_extracted": self.rows_extracted,
            "rows_cleaned": self.rows_cleaned,
            "rows_loaded": self.rows_loaded,
            "duplicates_removed": self.duplicates_removed,
            "invalid_records": self.invalid_records,
            "scd_inserted": self.scd_inserted,
            "scd_updated": self.scd_updated,
            "errors": list(self.errors),
            "duration_seconds": round(self.duration_seconds, 4),
        }


class BaseETL(ABC):
    """Abstract base class enforcing the Extract-Transform-Load contract.

    Every concrete ETL subclass must implement:
      - extract()
      - transform(raw_data)
      - load(transformed_data)
    """

    def __init__(self, db_manager: DatabaseManager, job_name: str | None = None) -> None:
        self._db_manager = db_manager
        self._job_name = job_name or self.__class__.__name__
        self._metrics = ETLMetrics(job_name=self._job_name)
        self._logger = logging.getLogger(f"{__name__}.{self._job_name}")

    @property
    def db_manager(self) -> DatabaseManager:
        """Expose the encapsulated DatabaseManager instance to subclasses."""
        return self._db_manager

    @property
    def job_name(self) -> str:
        """Return the human-readable ETL job name."""
        return self._job_name

    @property
    def metrics(self) -> ETLMetrics:
        """Return the ETLMetrics object for this job."""
        return self._metrics

    @abstractmethod
    def extract(self) -> Any:
        """Extract raw source data from the operational database or generator."""

    @abstractmethod
    def transform(self, raw_data: Any) -> Any:
        """Clean, standardize, deduplicate, and reshape extracted records."""

    @abstractmethod
    def load(self, transformed_data: Any) -> int:
        """Load transformed records into the target data warehouse table(s)."""

    def run(self) -> ETLMetrics:
        """Execute the full Extract -> Transform -> Load lifecycle with logging."""
        self._metrics = ETLMetrics(job_name=self._job_name, status="RUNNING")
        start_time = time.perf_counter()
        self._logger.info("Starting ETL job: %s", self._job_name)

        try:
            raw_data = self.extract()
            self._logger.info(
                "[%s] Extract completed: %d row(s).",
                self._job_name,
                self._metrics.rows_extracted,
            )

            transformed_data = self.transform(raw_data)
            self._logger.info(
                "[%s] Transform completed: %d row(s) ready, %d duplicate(s) removed, %d invalid record(s) handled.",
                self._job_name,
                self._metrics.rows_cleaned,
                self._metrics.duplicates_removed,
                self._metrics.invalid_records,
            )

            loaded_count = self.load(transformed_data)
            self._metrics.rows_loaded = loaded_count
            self._metrics.status = "SUCCESS"
            self._metrics.duration_seconds = time.perf_counter() - start_time

            self._logger.info(
                "[%s] Load completed: %d row(s) loaded in %.4fs | status=%s",
                self._job_name,
                self._metrics.rows_loaded,
                self._metrics.duration_seconds,
                self._metrics.status,
            )
            return self._metrics

        except ETLException as exc:
            self._metrics.status = "FAILED"
            self._metrics.duration_seconds = time.perf_counter() - start_time
            self._metrics.errors.append(str(exc))
            self._logger.error(
                "[%s] ETL job failed after %.4fs: %s",
                self._job_name,
                self._metrics.duration_seconds,
                exc,
            )
            raise
        except Exception as exc:
            self._metrics.status = "FAILED"
            self._metrics.duration_seconds = time.perf_counter() - start_time
            self._metrics.errors.append(f"Unexpected error: {exc}")
            self._logger.exception(
                "[%s] Unexpected failure after %.4fs: %s",
                self._job_name,
                self._metrics.duration_seconds,
                exc,
            )
            raise
