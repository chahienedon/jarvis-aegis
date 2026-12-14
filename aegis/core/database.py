"""Database Integration — SQLAlchemy ORM for structured data storage.

Provides a unified database interface supporting SQLite, PostgreSQL, and MySQL.
Includes schema management, query builder, and migration support.
"""
import json
import logging
from pathlib import Path
from typing import Optional, Dict, Any, List
from dataclasses import dataclass, asdict

logger = logging.getLogger(__name__)


@dataclass
class DBConfig:
    engine: str = "sqlite"
    database: str = ""
    host: str = "localhost"
    port: int = 5432
    username: str = ""
    password: str = ""
    pool_size: int = 5

    def to_dict(self) -> dict:
        return asdict(self)

    def get_url(self) -> str:
        if self.engine == "sqlite":
            db = self.database or str(Path.home() / ".aegis" / "aegis.db")
            return f"sqlite:///{db}"
        elif self.engine == "postgresql":
            return f"postgresql://{self.username}:{self.password}@{self.host}:{self.port}/{self.database}"
        elif self.engine == "mysql":
            return f"mysql+pymysql://{self.username}:{self.password}@{self.host}:{self.port}/{self.database}"
        return f"sqlite:///aegis.db"


class DatabaseManager:
    """Manages database connections and schema."""

    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir)
        self._config_file = self.base_dir / "memory" / "database.json"
        self._config = self._load_config()
        self._engine = None
        self._session_factory = None

    def _load_config(self) -> DBConfig:
        if self._config_file.exists():
            try:
                data = json.loads(self._config_file.read_text(encoding="utf-8"))
                return DBConfig(**data)
            except Exception:
                pass
        return DBConfig()

    def _save_config(self):
        self._config_file.parent.mkdir(parents=True, exist_ok=True)
        self._config_file.write_text(
            json.dumps(self._config.to_dict(), indent=2),
            encoding="utf-8"
        )

    def configure(self, **kwargs) -> bool:
        for k, v in kwargs.items():
            if hasattr(self._config, k):
                setattr(self._config, k, v)
        self._save_config()
        return True

    def get_engine(self):
        if self._engine is None:
            try:
                from sqlalchemy import create_engine
                url = self._config.get_url()
                self._engine = create_engine(url, echo=False)
            except ImportError:
                logger.warning("SQLAlchemy not installed")
                return None
            except Exception as e:
                logger.error(f"Database connection failed: {e}")
                return None
        return self._engine

    def execute_raw(self, query: str) -> Dict[str, Any]:
        """Execute a raw SQL query."""
        engine = self.get_engine()
        if not engine:
            return {"error": "Database not available"}
        try:
            from sqlalchemy import text
            with engine.connect() as conn:
                result = conn.execute(text(query))
                if result.returns_rows:
                    rows = [dict(row._mapping) for row in result]
                    return {"success": True, "rows": rows, "count": len(rows)}
                else:
                    conn.commit()
                    return {"success": True, "rows_affected": result.rowcount}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def list_tables(self) -> List[str]:
        engine = self.get_engine()
        if not engine:
            return []
        try:
            from sqlalchemy import inspect
            inspector = inspect(engine)
            return inspector.get_table_names()
        except Exception:
            return []

    def get_schema(self, table: str) -> List[Dict[str, Any]]:
        engine = self.get_engine()
        if not engine:
            return []
        try:
            from sqlalchemy import inspect
            inspector = inspect(engine)
            columns = inspector.get_columns(table)
            return [{"name": c["name"], "type": str(c["type"]), "nullable": c.get("nullable", True)}
                    for c in columns]
        except Exception:
            return []

    def create_table(self, name: str, columns: Dict[str, str]) -> bool:
        engine = self.get_engine()
        if not engine:
            return False
        import re
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
            return False
        for col in columns:
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", col):
                return False
        try:
            from sqlalchemy import text
            col_defs = ", ".join(f"{col} {typ}" for col, typ in columns.items())
            with engine.connect() as conn:
                conn.execute(text(f"CREATE TABLE IF NOT EXISTS {name} ({col_defs})"))
                conn.commit()
            return True
        except Exception as e:
            logger.error(f"Create table failed: {e}")
            return False

    def drop_table(self, name: str) -> bool:
        engine = self.get_engine()
        if not engine:
            return False
        import re
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
            return False
        try:
            from sqlalchemy import text
            with engine.connect() as conn:
                conn.execute(text(f"DROP TABLE IF EXISTS {name}"))
                conn.commit()
            return True
        except Exception:
            return False

    def get_status(self) -> Dict[str, Any]:
        engine = self.get_engine()
        return {
            "engine": self._config.engine,
            "connected": engine is not None,
            "url": self._config.get_url().split("@")[-1] if "@" in self._config.get_url() else self._config.engine,
            "tables": self.list_tables() if engine else [],
        }
