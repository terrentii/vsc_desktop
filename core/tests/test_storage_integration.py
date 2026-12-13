from mys_storage import create_vault

FAST = {"time_cost": 1, "memory_cost": 8, "parallelism": 1}


def test_file_message_round_trips(tmp_path):
    v = create_vault(str(tmp_path / "v.db"), b"pw", params=FAST)
    conv = v.conversations.add(mode="decentralized")
    v.messages.add(
        conv, direction="in", status="received", body=b"file-bytes",
        kind="file", filename="doc.pdf", mime_type="application/pdf",
    )
    row = v.messages.list(conv)[0]
    assert row["kind"] == "file"
    assert row["filename"] == "doc.pdf"
    assert row["mime_type"] == "application/pdf"
    assert row["body"] == b"file-bytes"
    v.close()
