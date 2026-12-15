"""Chatty sin configurar variables: Client ID por defecto y clave generada.

Cubre las reglas del BRIEF: variable > defecto > desactivado para el Client ID;
clave de `chatty.key` junto a la base si no hay variable; fallos sin caer al
fichero ni sobrescribir una clave válida; y que ni la clave ni el Client ID
aparezcan en logs, excepciones o respuestas.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from sgpanel.central import config as central_config
from sgpanel.central.chatty import ChattyStore
from sgpanel.central.chatty_twitch import (
    CHATTY_KEY_FILE,
    ChattyAccounts,
    SecretKeyError,
    load_secret_box,
)

from .central_helpers import make_central_config

def _spec(tmp_path: Path):
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    return cfg, central_config.load(cfg).chatty


def _accounts(tmp_path: Path, env: dict[str, str], default_client_id: str | None = None):
    cfg, chatty = _spec(tmp_path)
    store = ChattyStore(cfg.db_path, chatty)
    if default_client_id is None:
        accounts = ChattyAccounts(cfg.db_path, chatty, store, env=env)
    else:
        accounts = ChattyAccounts(
            cfg.db_path, chatty, store, env=env, default_client_id=default_client_id
        )
    return accounts, chatty, cfg


def _key_path(cfg) -> Path:
    return Path(cfg.db_path).parent / CHATTY_KEY_FILE


# -- Client ID: variable > defecto > desactivado -----------------------------


def test_client_id_la_variable_manda_sobre_el_defecto(tmp_path: Path):
    key = Fernet.generate_key().decode()
    accounts, _chatty, _cfg = _accounts(
        tmp_path,
        {"SGPANEL_TWITCH_CLIENT_ID": "env-id", "SGPANEL_CHATTY_KEY": key},
        default_client_id="default-id",
    )
    assert accounts.enabled is True
    assert accounts.client is not None
    assert accounts.client.client_id == "env-id"
    assert accounts.missing_env() == []
    assert accounts.capabilities()["accounts"] is True


def test_client_id_usa_el_defecto_si_la_variable_esta_vacia(tmp_path: Path):
    key = Fernet.generate_key().decode()
    accounts, _chatty, _cfg = _accounts(
        tmp_path,
        {"SGPANEL_CHATTY_KEY": key},
        default_client_id="default-id",
    )
    assert accounts.enabled is True
    assert accounts.client is not None
    assert accounts.client.client_id == "default-id"
    assert accounts.missing_env() == []
    assert accounts.capabilities()["accounts"] is True


def test_client_id_sin_variable_ni_defecto_desactiva(tmp_path: Path):
    key = Fernet.generate_key().decode()
    accounts, _chatty, _cfg = _accounts(
        tmp_path,
        {"SGPANEL_CHATTY_KEY": key},
        default_client_id="",
    )
    assert accounts.enabled is False
    assert accounts.client is None
    assert accounts.missing_env() == ["SGPANEL_TWITCH_CLIENT_ID"]
    assert accounts.capabilities()["accounts"] is False


def test_default_client_id_toma_la_constante_si_no_se_inyecta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from sgpanel.central import chatty_twitch

    monkeypatch.setattr(chatty_twitch, "DEFAULT_TWITCH_CLIENT_ID", "const-id")
    key = Fernet.generate_key().decode()
    accounts, _chatty, _cfg = _accounts(tmp_path, {"SGPANEL_CHATTY_KEY": key})
    assert accounts.enabled is True
    assert accounts.client is not None
    assert accounts.client.client_id == "const-id"


# -- Clave generada en `chatty.key` ------------------------------------------


def test_sin_variable_ni_fichero_genera_clave_y_cuentas_activas(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    with caplog.at_level(logging.WARNING, logger="sgpanel.chatty"):
        accounts, _chatty, cfg = _accounts(tmp_path, {}, default_client_id="cid")
    path = _key_path(cfg)
    assert path.is_file()
    assert accounts.enabled is True
    assert accounts.box is not None
    assert accounts.missing_env() == []
    assert accounts.capabilities()["accounts"] is True

    raw = path.read_text("utf-8").strip()
    assert Fernet(raw.encode("ascii"))  # clave Fernet válida
    notices = [
        record for record in caplog.records if "generada clave de Chatty" in record.getMessage()
    ]
    assert len(notices) == 1
    message = notices[0].getMessage()
    assert str(path) in message
    assert "copia de seguridad" in message
    assert raw not in caplog.text

    # Segunda construcción: lee el mismo fichero, no lo reescribe ni avisa otra vez.
    token = accounts.box.encrypt("token-secreto")
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="sgpanel.chatty"):
        second, _chatty, _cfg = _accounts(tmp_path, {}, default_client_id="cid")
    assert second.enabled is True
    assert second.box is not None
    assert path.read_text("utf-8").strip() == raw
    assert second.box.decrypt(token) == "token-secreto"
    assert "generada clave de Chatty" not in caplog.text


def test_variable_invalida_es_error_aunque_exista_fichero_valido(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    cfg, chatty = _spec(tmp_path)
    path = _key_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(Fernet.generate_key().decode() + "\n", encoding="utf-8")
    before = path.read_bytes()
    bad = "no-es-una-clave-ferneta"

    with caplog.at_level(logging.WARNING, logger="sgpanel.chatty"):
        with pytest.raises(SecretKeyError) as exc:
            load_secret_box(chatty, {"SGPANEL_CHATTY_KEY": bad}, cfg.db_path)
    assert bad not in str(exc.value)
    assert path.read_bytes() == before

    accounts, _chatty, _cfg = _accounts(
        tmp_path,
        {"SGPANEL_TWITCH_CLIENT_ID": "cid", "SGPANEL_CHATTY_KEY": bad},
        default_client_id="cid",
    )
    assert accounts.enabled is False
    assert accounts.box is None
    assert "SGPANEL_CHATTY_KEY" in accounts.missing_env()
    assert bad not in caplog.text
    assert bad not in repr(accounts.missing_env())
    assert path.read_bytes() == before


def test_fichero_invalido_es_error_y_queda_intacto(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    cfg, chatty = _spec(tmp_path)
    path = _key_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    garbage = b"esto no es una clave fernet\n"
    path.write_bytes(garbage)

    with caplog.at_level(logging.WARNING, logger="sgpanel.chatty"):
        with pytest.raises(SecretKeyError) as exc:
            load_secret_box(chatty, {}, cfg.db_path)
    assert "no contiene una clave Fernet válida" in str(exc.value)
    assert "esto no es una clave" not in str(exc.value)
    assert path.read_bytes() == garbage

    with caplog.at_level(logging.WARNING, logger="sgpanel.chatty"):
        accounts, _chatty, _cfg = _accounts(tmp_path, {}, default_client_id="cid")
    assert accounts.enabled is False
    assert accounts.box is None
    assert "SGPANEL_CHATTY_KEY" in accounts.missing_env()
    assert path.read_bytes() == garbage
    assert "esto no es una clave" not in caplog.text


def test_la_clave_de_la_variable_no_sale_en_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    key = Fernet.generate_key().decode()
    with caplog.at_level(logging.DEBUG, logger="sgpanel.chatty"):
        accounts, _chatty, _cfg = _accounts(
            tmp_path,
            {"SGPANEL_TWITCH_CLIENT_ID": "cid", "SGPANEL_CHATTY_KEY": key},
            default_client_id="cid",
        )
    assert accounts.enabled is True
    assert key not in caplog.text
    assert "cid" not in caplog.text


# -- cuándo se genera y carreras ---------------------------------------------


def test_no_genera_clave_con_chatty_desactivado(tmp_path: Path):
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": False}})
    chatty = central_config.load(cfg).chatty
    accounts = ChattyAccounts(cfg.db_path, chatty, env={}, default_client_id="cid")
    assert accounts.enabled is False
    assert not _key_path(cfg).exists()


def test_no_genera_clave_sin_client_id(tmp_path: Path):
    accounts, _chatty, cfg = _accounts(tmp_path, {}, default_client_id="")
    assert accounts.enabled is False
    assert not _key_path(cfg).exists()


def test_una_clave_creada_a_la_vez_por_otro_proceso_no_se_pisa(tmp_path: Path, monkeypatch):
    """Si otro proceso crea `chatty.key` entre la comprobación y la escritura, gana el suyo."""
    from sgpanel.central import chatty_twitch

    cfg, chatty = _spec(tmp_path)
    path = _key_path(cfg)
    theirs = Fernet.generate_key().decode("ascii")
    real_write = chatty_twitch._write_key_file

    def racing_write(target: Path, key: str) -> bool:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(theirs + "\n", encoding="ascii")  # el otro proceso llega primero
        return real_write(target, key)

    monkeypatch.setattr(chatty_twitch, "_write_key_file", racing_write)
    box = load_secret_box(chatty, {}, cfg.db_path)
    assert path.read_text(encoding="ascii").strip() == theirs
    assert box is not None
    token = Fernet(theirs.encode("ascii")).encrypt(b"t").decode("ascii")
    assert box.decrypt(token) == "t"
    assert not list(path.parent.glob(".chatty.key.*.tmp"))
