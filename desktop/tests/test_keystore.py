import keyring
from mys_desktop import keystore
from mys_desktop.controller import AppController


def test_broken_system_storage_asks_for_master_password(tmp_path, monkeypatch):
    def broken(*_):
        raise OSError("служба паролей не запустилась")
    for name in ("get_password", "set_password", "delete_password"):
        monkeypatch.setattr(keyring, name, broken)
    vault = AppController(str(tmp_path / "vault.db"))
    assert keystore.open_vault(vault) is False and not vault.vault_exists()
    keystore.forget(vault.path)
