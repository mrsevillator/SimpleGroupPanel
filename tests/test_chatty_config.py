"""Configuración de Chatty (PLAN-FINAL §4.A y §4.B; tests 27-28 del plan base).

Comprueba los valores por defecto, el rechazo de claves y rangos (fail-closed) y
que los `capabilities` dependen solo de las dos variables de entorno.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from sgpanel.central import config as central_config
from sgpanel.central.chatty import ChattyStore
from sgpanel.central.chatty_twitch import ChattyAccounts
from sgpanel.config import ConfigError

from .central_helpers import make_central_config


def _spec(tmp_path: Path, chatty: dict | None = None):
    cfg = make_central_config(tmp_path, central={"chatty": chatty or {}})
    return cfg, central_config.load(cfg)


def test_valores_por_defecto(tmp_path: Path):
    _cfg, spec = _spec(tmp_path)
    chatty = spec.chatty
    assert chatty.enabled is False
    assert chatty.retention_days == 30.0
    assert chatty.max_channels == 100
    assert chatty.match_threshold == 0.85
    assert chatty.min_name_length == 5
    assert "survivor" in chatty.ignore_names
    assert "nightbot" in chatty.ignore_viewers
    assert chatty.alert_close_after_seconds == 600.0
    assert chatty.chatters_poll_seconds == 60.0
    assert chatty.idle_expire_minutes == 30.0
    assert chatty.download_max_rows == 200_000
    assert chatty.client_id_env == "SGPANEL_TWITCH_CLIENT_ID"
    assert chatty.key_env == "SGPANEL_CHATTY_KEY"


def test_clave_desconocida_es_config_error(tmp_path: Path):
    with pytest.raises(ConfigError) as exc:
        _spec(tmp_path, {"match_mode": "exact"})
    assert "claves desconocidas" in str(exc.value)
    assert "panel.toml" in str(exc.value)


@pytest.mark.parametrize(
    "chatty",
    [
        {"max_channels": 101},
        {"chatters_poll_seconds": 10},
        {"match_threshold": 0.5},
        {"match_threshold": 1.5},
        {"retention_days": 0},
        {"min_name_length": 0},
    ],
)
def test_rangos_invalidos_son_config_error(tmp_path: Path, chatty: dict):
    with pytest.raises(ConfigError):
        _spec(tmp_path, chatty)


def test_umbral_en_el_limite_vale(tmp_path: Path):
    _cfg, spec = _spec(tmp_path, {"match_threshold": 0.7})
    assert spec.chatty.match_threshold == 0.7
    _cfg, spec = _spec(tmp_path, {"match_threshold": 1.0})
    assert spec.chatty.match_threshold == 1.0


def _accounts(tmp_path: Path, env: dict[str, str]) -> ChattyAccounts:
    cfg, spec = _spec(tmp_path, {"enabled": True})
    store = ChattyStore(cfg.db_path, spec.chatty)
    return ChattyAccounts(cfg.db_path, spec.chatty, store, env=env)


def test_sin_variables_las_cuentas_estan_apagadas(tmp_path: Path):
    cfg, spec = _spec(tmp_path, {"enabled": True})
    accounts = ChattyAccounts(cfg.db_path, spec.chatty, env={}, default_client_id="")
    assert accounts.enabled is False
    assert accounts.capabilities() == {
        "accounts": False,
        "irc_auth": False,
        "helix_chatters": False,
        "live": False,
    }
    # Sin Client ID (variable y defecto vacíos) no se genera clave: faltan las dos.
    assert accounts.missing_env() == ["SGPANEL_TWITCH_CLIENT_ID", "SGPANEL_CHATTY_KEY"]
    assert not (cfg.db_path.parent / "chatty.key").exists()


def test_solo_client_id_no_basta(tmp_path: Path):
    accounts = _accounts(tmp_path, {"SGPANEL_TWITCH_CLIENT_ID": "abc"})
    # Con Client ID y la clave generada en `chatty.key`, las cuentas se activan.
    assert accounts.enabled is True
    assert accounts.missing_env() == []
    assert (tmp_path / "data" / "chatty.key").is_file()


def test_clave_fernet_invalida_apaga_las_cuentas_sin_echar_el_valor(tmp_path: Path):
    accounts = _accounts(
        tmp_path,
        {"SGPANEL_TWITCH_CLIENT_ID": "abc", "SGPANEL_CHATTY_KEY": "no-es-una-clave"},
    )
    assert accounts.enabled is False
    assert "SGPANEL_CHATTY_KEY" in accounts.missing_env()
    assert "no-es-una-clave" not in repr(accounts.missing_env())


def test_con_las_dos_variables_las_cuentas_se_activan(tmp_path: Path):
    key = Fernet.generate_key().decode()
    accounts = _accounts(
        tmp_path, {"SGPANEL_TWITCH_CLIENT_ID": "abc", "SGPANEL_CHATTY_KEY": key}
    )
    assert accounts.enabled is True
    assert accounts.missing_env() == []
    assert accounts.capabilities()["accounts"] is True
    # Sin ninguna cuenta guardada, no hay lista completa ni directo.
    assert accounts.capabilities()["helix_chatters"] is False
    assert accounts.capabilities()["live"] is False
