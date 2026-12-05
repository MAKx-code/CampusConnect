"""Exercise the same SQLite database upgrade used to start a fresh local demo."""

import sqlite3

import pytest

from app import create_app


@pytest.mark.parametrize("interrupted", [False, True], ids=["fresh", "interrupted"])
def test_post_sharing_migration_reaches_head(tmp_path, monkeypatch, interrupted):
    db_path = tmp_path / "demo.db"
    from app.config import DevelopmentConfig

    monkeypatch.setattr(DevelopmentConfig, "SQLALCHEMY_DATABASE_URI", f"sqlite:///{db_path}")
    runner = create_app("development").test_cli_runner()

    if interrupted:
        result = runner.invoke(args=["db", "upgrade", "c2d3e4f5a6b7"])
        assert result.exit_code == 0, result.output
        with sqlite3.connect(db_path) as conn:
            conn.execute("ALTER TABLE posts ADD COLUMN share_of_id VARCHAR(36)")

    result = runner.invoke(args=["db", "upgrade"])
    assert result.exit_code == 0, result.output

    with sqlite3.connect(db_path) as conn:
        constraints = conn.execute("PRAGMA foreign_key_list(posts)").fetchall()
        assert any(row[2:5] == ("posts", "share_of_id", "id") and row[6] == "SET NULL"
                   for row in constraints)
        assert "is_deleted" in {row[1] for row in conn.execute("PRAGMA table_info(teams)")}
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
