import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from api.schemas.tasks import TaskView


class SQLiteTaskStore:
    """Persist the task dashboard for a single local service process."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS workspace_tasks (
                id TEXT PRIMARY KEY, tenant TEXT NOT NULL, subject TEXT NOT NULL,
                payload TEXT NOT NULL)""")
            yield db

    def load(self) -> list[tuple[tuple[str, str], TaskView]]:
        with self.connection() as db:
            return [
                ((tenant, subject), TaskView.model_validate_json(payload))
                for tenant, subject, payload in db.execute(
                    "SELECT tenant, subject, payload FROM workspace_tasks ORDER BY rowid"
                )
            ]

    def save(self, owner: tuple[str, str], view: TaskView) -> None:
        with self.connection() as db:
            db.execute(
                "INSERT INTO workspace_tasks VALUES (?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                (view.run_id, *owner, view.model_dump_json(exclude_unset=True)),
            )

    def delete(self, run_id: str) -> None:
        with self.connection() as db:
            db.execute("DELETE FROM workspace_tasks WHERE id=?", (run_id,))
