import sqlcipher3

from mys_storage import migrations


def _conn():
    return sqlcipher3.connect(":memory:")


def test_migrate_creates_all_tables():
    conn = _conn()
    migrations.migrate(conn)
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()
    names = {r[0] for r in rows}
    assert {
        "settings", "identities", "contacts",
        "conversations", "messages", "p2p_memory",
    } <= names


def test_migrate_sets_user_version():
    conn = _conn()
    migrations.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == migrations.TARGET_VERSION


def test_migrate_is_idempotent():
    conn = _conn()
    migrations.migrate(conn)
    migrations.migrate(conn)  # повторный запуск не падает и не дублирует
    count = conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='messages'"
    ).fetchone()[0]
    assert count == 1


def test_migrate_adds_file_columns_to_messages():
    conn = _conn()
    migrations.migrate(conn)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(messages)").fetchall()}
    assert {"kind", "filename", "mime_type"} <= cols


def test_migrate_adds_media_ref_column():
    conn = _conn()
    migrations.migrate(conn)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(messages)").fetchall()}
    assert "media_ref" in cols
    assert migrations.TARGET_VERSION == 8


def test_migrate_adds_reply_columns():
    conn = _conn()
    migrations.migrate(conn)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(messages)").fetchall()}
    assert {"reply_author", "reply_snippet"} <= cols


def test_migrate_adds_p2p_prs_column():
    conn = _conn()
    migrations.migrate(conn)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(conversations)").fetchall()}
    assert "p2p_prs" in cols


def test_version_2_keeps_channels_and_drops_old_keys():
    conn = _conn()
    for version, statements in migrations.MIGRATIONS[:7]:
        for stmt in statements:
            conn.execute(stmt)
        conn.execute(f"PRAGMA user_version = {version}")
    conn.execute("INSERT INTO conversations(mode, room_id, p2p_prs, created_at) VALUES('decentralized', x'01', x'02', 0)")
    conn.execute("INSERT INTO messages(conversation_id, direction, body, status) VALUES(1, 'in', x'6869', 'received')")
    conn.execute("INSERT INTO ratchet_state VALUES(1, x'00', 0)")
    migrations.migrate(conn)
    assert conn.execute("SELECT p2p_version, room_id FROM conversations").fetchone() == (1, b"\x01")
    assert conn.execute("SELECT body FROM messages").fetchone() == (b"hi",)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert "ratchet_state" not in tables and "p2p_memory" in tables
