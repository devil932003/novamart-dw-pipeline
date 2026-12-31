"""Database connection pooling, transaction management, and custom exceptions.

This module encapsulates all database credentials (loaded strictly from
environment variables via python-dotenv), manages separate connection pools
for the OLTP (novamart_oltp) and OLAP (novamart_dw) databases, handles
cursor lifecycles safely using context managers, and ensures credentials are
never written to application logs.
"""

from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from typing import Any, Generator, Optional

from dotenv import load_dotenv

try:
    import mysql.connector
    from mysql.connector import Error as MySQLError
    from mysql.connector.pooling import MySQLConnectionPool, PooledMySQLConnection
except ImportError:  # pragma: no cover - surfaced clearly at runtime
    mysql = None  # type: ignore[assignment]
    MySQLError = Exception  # type: ignore[assignment,misc]
    MySQLConnectionPool = None  # type: ignore[assignment,misc]
    PooledMySQLConnection = Any  # type: ignore[assignment,misc]

logger = logging.getLogger(__name__)


# -----------------------------------------------------------------------------
# Custom ETL Exception Hierarchy
# -----------------------------------------------------------------------------
class ETLException(Exception):
    """Base exception for all NovaMart ETL pipeline errors."""


class DatabaseConnectionError(ETLException):
    """Raised when connecting to or pooling a database fails."""


class TransformationError(ETLException):
    """Raised when cleaning, validation, or schema mapping fails."""


class DataLoadError(ETLException):
    """Raised when loading records into the target warehouse fails."""


# -----------------------------------------------------------------------------
# Database Manager
# -----------------------------------------------------------------------------
class DatabaseManager:
    """Encapsulates OLTP and OLAP MySQL connection pools and transactions.

    Credentials are read exclusively from environment variables:
      OLTP: OLTP_DB_HOST, OLTP_DB_PORT, OLTP_DB_USER, OLTP_DB_PASSWORD, OLTP_DB_NAME
      OLAP: OLAP_DB_HOST, OLAP_DB_PORT, OLAP_DB_USER, OLAP_DB_PASSWORD, OLAP_DB_NAME
      Pool: DB_POOL_SIZE (optional, default 5)
    """

    def __init__(self, env_file: Optional[str] = None, pool_size: Optional[int] = None) -> None:
        if env_file:
            load_dotenv(dotenv_path=env_file, override=False)
        else:
            load_dotenv(override=False)

        self._pool_size = int(pool_size or os.getenv("DB_POOL_SIZE", "5"))
        self._oltp_config = self._load_db_config(prefix="OLTP_DB", default_db="novamart_oltp")
        self._olap_config = self._load_db_config(prefix="OLAP_DB", default_db="novamart_dw")

        self._oltp_pool: Optional[MySQLConnectionPool] = None
        self._olap_pool: Optional[MySQLConnectionPool] = None

    @staticmethod
    def _load_db_config(prefix: str, default_db: str) -> dict[str, Any]:
        """Read database settings from environment variables without defaults for secrets."""
        host = os.getenv(f"{prefix}_HOST", "127.0.0.1")
        port_raw = os.getenv(f"{prefix}_PORT", "3306")
        user = os.getenv(f"{prefix}_USER")
        password = os.getenv(f"{prefix}_PASSWORD")
        database = os.getenv(f"{prefix}_NAME", default_db)

        missing = [
            name
            for name, val in (
                (f"{prefix}_USER", user),
                (f"{prefix}_PASSWORD", password),
            )
            if val is None or val == ""
        ]
        if missing:
            raise DatabaseConnectionError(
                f"Missing required environment variable(s): {', '.join(missing)}. "
                "Copy .env.example to .env and configure your MySQL credentials."
            )

        try:
            port = int(port_raw)
        except ValueError as exc:
            raise DatabaseConnectionError(
                f"Invalid port value for {prefix}_PORT: {port_raw!r}"
            ) from exc

        return {
            "host": host,
            "port": port,
            "user": user,
            "password": password,
            "database": database,
            "charset": "utf8mb4",
            "autocommit": False,
        }

    def _safe_target_label(self, config: dict[str, Any]) -> str:
        """Return a log-safe connection descriptor that never exposes credentials."""
        return f"{config['host']}:{config['port']}/{config['database']}"

    def initialize_pools(self) -> None:
        """Create separate connection pools for OLTP and OLAP databases."""
        if mysql is None or MySQLConnectionPool is None:
            raise DatabaseConnectionError(
                "mysql-connector-python is not installed. Run: pip install -r requirements.txt"
            )

        if self._oltp_pool is None:
            try:
                self._oltp_pool = MySQLConnectionPool(
                    pool_name="novamart_oltp_pool",
                    pool_size=self._pool_size,
                    pool_reset_session=True,
                    **self._oltp_config,
                )
                logger.info(
                    "Initialized OLTP connection pool (size=%d) for %s",
                    self._pool_size,
                    self._safe_target_label(self._oltp_config),
                )
            except MySQLError as exc:
                raise DatabaseConnectionError(
                    f"Failed to initialize OLTP pool for {self._safe_target_label(self._oltp_config)}: {exc}"
                ) from exc

        if self._olap_pool is None:
            try:
                self._olap_pool = MySQLConnectionPool(
                    pool_name="novamart_olap_pool",
                    pool_size=self._pool_size,
                    pool_reset_session=True,
                    **self._olap_config,
                )
                logger.info(
                    "Initialized OLAP connection pool (size=%d) for %s",
                    self._pool_size,
                    self._safe_target_label(self._olap_config),
                )
            except MySQLError as exc:
                raise DatabaseConnectionError(
                    f"Failed to initialize OLAP pool for {self._safe_target_label(self._olap_config)}: {exc}"
                ) from exc

    def _get_pool(self, target: str) -> MySQLConnectionPool:
        """Retrieve initialized pool by logical target ('oltp' or 'olap')."""
        if self._oltp_pool is None or self._olap_pool is None:
            self.initialize_pools()

        if target == "oltp":
            assert self._oltp_pool is not None
            return self._oltp_pool
        if target == "olap":
            assert self._olap_pool is not None
            return self._olap_pool
        raise ValueError(f"Unknown database target: {target!r}. Expected 'oltp' or 'olap'.")

    @contextmanager
    def get_connection(self, target: str) -> Generator[PooledMySQLConnection, None, None]:
        """Context manager that checks out a pooled connection and always returns it."""
        pool = self._get_pool(target)
        conn: Optional[PooledMySQLConnection] = None
        try:
            conn = pool.get_connection()
            yield conn
        except MySQLError as exc:
            raise DatabaseConnectionError(
                f"Database error on '{target}' connection: {exc}"
            ) from exc
        finally:
            if conn is not None and conn.is_connected():
                conn.close()  # Returns connection back to the pool

    @contextmanager
    def transaction(
        self, target: str, dictionary: bool = False
    ) -> Generator[Any, None, None]:
        """Context manager providing a transactional cursor with commit/rollback."""
        with self.get_connection(target) as conn:
            cursor = conn.cursor(dictionary=dictionary)
            try:
                yield cursor
                conn.commit()
            except Exception:
                conn.rollback()
                logger.warning("Rolled back transaction on '%s' database.", target)
                raise
            finally:
                cursor.close()

    def fetch_all(
        self, target: str, query: str, params: Optional[tuple[Any, ...]] = None
    ) -> list[dict[str, Any]]:
        """Execute a read-only SELECT query and return rows as dictionaries."""
        with self.get_connection(target) as conn:
            cursor = conn.cursor(dictionary=True)
            try:
                cursor.execute(query, params or ())
                return cursor.fetchall()
            except MySQLError as exc:
                raise DatabaseConnectionError(
                    f"Query failed on '{target}' database: {exc}"
                ) from exc
            finally:
                cursor.close()

    def fetch_scalar(
        self, target: str, query: str, params: Optional[tuple[Any, ...]] = None
    ) -> Any:
        """Execute a SELECT query returning a single scalar value."""
        with self.get_connection(target) as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(query, params or ())
                row = cursor.fetchone()
                return row[0] if row else None
            except MySQLError as exc:
                raise DatabaseConnectionError(
                    f"Scalar query failed on '{target}' database: {exc}"
                ) from exc
            finally:
                cursor.close()

    def verify_tables(self, target: str, required_tables: list[str]) -> None:
        """Verify that all required tables exist in the target schema."""
        db_name = (
            self._oltp_config["database"]
            if target == "oltp"
            else self._olap_config["database"]
        )
        rows = self.fetch_all(
            target,
            """
            SELECT TABLE_NAME
            FROM information_schema.TABLES
            WHERE TABLE_SCHEMA = %s
            """,
            (db_name,),
        )
        existing = {row["TABLE_NAME"].lower() for row in rows}
        missing = [t for t in required_tables if t.lower() not in existing]
        if missing:
            raise DatabaseConnectionError(
                f"Schema '{db_name}' is missing required table(s): {', '.join(missing)}. "
                "Execute the DDL scripts in sql/ before running the ETL pipeline."
            )
        logger.info("Verified %d required table(s) in schema '%s'.", len(required_tables), db_name)

    def close(self) -> None:
        """Release references to connection pools safely."""
        self._oltp_pool = None
        self._olap_pool = None
        logger.info("DatabaseManager connection pool references cleared.")
