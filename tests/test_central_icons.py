"""Iconos de objetos del central (BRIEF: iconos de objetos en el panel central).

Congela el contrato:

- `IconStore`: nombres de clase `^[A-Za-z0-9_]{1,128}$` guardados en minúsculas
  como `<clase>.png`, PNG validado (firma + IHDR 1..1024) y tope de 1 MiB;
- `[central.icons]` opcional con `upload_token_sha256` (sha256 hex minúsculas);
- `GET /api/icons` y `GET /api/icons/{clase}.png` con sesión;
- `PUT`/`DELETE /api/icons/{clase}` solo con Bearer y sin token configurado → 404.
"""

from __future__ import annotations

import hashlib
import struct
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from sgpanel.central import config as central_config
from sgpanel.central.icons import (
    CLASS_RE,
    MAX_ICON_BYTES,
    IconInvalid,
    IconStore,
    IconTooLarge,
)
from sgpanel.config import Config, ConfigError

from .central_helpers import (
    bearer,
    central_client,
    make_central_config,
    principal,
)

UPLOAD_TOKEN = "tok-iconos"
UPLOAD_HASH = hashlib.sha256(UPLOAD_TOKEN.encode("utf-8")).hexdigest()


def _chunk(kind: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + kind
        + payload
        + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
    )


def make_png(width: int = 1, height: int = 1) -> bytes:
    """PNG RGB mínimo y bien formado (con CRC) de `width` x `height`."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )


PNG = make_png(2, 2)


def _cfg(tmp_path: Path, *, upload: bool = True) -> Config:
    central = {"icons": {"upload_token_sha256": UPLOAD_HASH}} if upload else {}
    return make_central_config(tmp_path, central=central)


def _error(cfg: Config) -> str:
    with pytest.raises(ConfigError) as exc:
        central_config.load(cfg)
    return str(exc.value)


# -- IconStore ---------------------------------------------------------------


def test_store_saves_lowercase_and_lists_sorted(tmp_path: Path):
    store = IconStore(tmp_path / "icons")
    store.put("AKM", PNG)
    store.put("Bandage", PNG)
    assert (tmp_path / "icons" / "akm.png").read_bytes() == PNG
    assert (tmp_path / "icons" / "bandage.png").is_file()
    assert store.names() == ["akm", "bandage"]
    assert store.read("AKM") == PNG
    assert store.read("noexiste") is None


def test_store_names_ignores_non_png_and_invalid_names(tmp_path: Path):
    store = IconStore(tmp_path / "icons")
    store.put("akm", PNG)
    extra = tmp_path / "icons"
    (extra / "notas.txt").write_text("x", encoding="utf-8")
    (extra / "Raro.png").write_bytes(PNG)  # mayúsculas: no es nombre guardado
    (extra / "mal-nombre.png").write_bytes(PNG)
    (extra / "vacio.png").mkdir()  # directorio con sufijo .png
    assert store.names() == ["akm"]


def test_store_missing_directory_lists_empty_and_put_creates_it(tmp_path: Path):
    store = IconStore(tmp_path / "no-existe" / "icons")
    assert store.names() == []
    assert store.read("akm") is None
    store.put("akm", PNG)
    assert (tmp_path / "no-existe" / "icons" / "akm.png").is_file()
    assert store.names() == ["akm"]


@pytest.mark.parametrize(
    "bad_name",
    ["", "a" * 129, "con espacio", "con-guion", "../akm", "akm.png", "ñ", "a/b"],
)
def test_store_rejects_invalid_class_names(tmp_path: Path, bad_name: str):
    store = IconStore(tmp_path / "icons")
    with pytest.raises(ValueError):
        store.put(bad_name, PNG)
    with pytest.raises(ValueError):
        store.read(bad_name)
    with pytest.raises(ValueError):
        store.delete(bad_name)
    assert store.names() == []


def test_store_accepts_name_at_the_length_limit(tmp_path: Path):
    name = "a" * 128
    assert CLASS_RE.fullmatch(name)
    store = IconStore(tmp_path / "icons")
    store.put(name, PNG)
    assert store.names() == [name]


@pytest.mark.parametrize(
    "bad_png",
    [
        b"",
        b"not a png",
        b"\x89PNG\r\n\x1a\n",  # firma sin IHDR
        b"\x89PNG\r\n\x1a\n" + b"\x00" * 40,  # IHDR ilegible
    ],
)
def test_store_rejects_invalid_png(tmp_path: Path, bad_png: bytes):
    store = IconStore(tmp_path / "icons")
    with pytest.raises(IconInvalid):
        store.put("akm", bad_png)
    assert not (tmp_path / "icons" / "akm.png").exists()


@pytest.mark.parametrize("size", [(0, 1), (1, 0), (1025, 1), (1, 1025), (2048, 2048)])
def test_store_rejects_dimensions_out_of_range(tmp_path: Path, size: tuple[int, int]):
    store = IconStore(tmp_path / "icons")
    with pytest.raises(IconInvalid):
        store.put("akm", make_png(*size))
    assert not (tmp_path / "icons" / "akm.png").exists()


def test_store_accepts_max_dimensions(tmp_path: Path):
    store = IconStore(tmp_path / "icons")
    store.put("mapa", make_png(1024, 1024))
    assert store.read("mapa") is not None


def test_store_rejects_too_large_and_leaves_previous_icon(tmp_path: Path):
    store = IconStore(tmp_path / "icons")
    store.put("akm", PNG)
    oversized = PNG + b"\x00" * (MAX_ICON_BYTES - len(PNG) + 1)
    with pytest.raises(IconTooLarge):
        store.put("akm", oversized)
    assert (tmp_path / "icons" / "akm.png").read_bytes() == PNG
    # No queda ningún `.tmp` de una escritura fallida.
    assert list((tmp_path / "icons").glob("*.tmp")) == []


@pytest.mark.parametrize("change", ["put", "delete"])
def test_un_icono_se_cambia_aunque_alguien_lo_este_leyendo(tmp_path: Path, change: str):
    """En Windows, un fichero abierto no se deja cambiar ni borrar: se repite hasta que queda libre."""
    store = IconStore(tmp_path)
    store.put("AKM", make_png(1, 1))
    with ThreadPoolExecutor(1) as other:
        with open(tmp_path / "akm.png", "rb"):
            changing = other.submit(store.put, "AKM", make_png(2, 2)) if change == "put" else other.submit(store.delete, "AKM")
            time.sleep(0.1)
        changing.result(5)
    assert store.names() == (["akm"] if change == "put" else [])
    if change == "put":
        assert (tmp_path / "akm.png").read_bytes() == make_png(2, 2)


def test_leer_un_icono_justo_cuando_cambia_no_dice_que_falta(tmp_path: Path, monkeypatch):
    """Mientras se cambia, Windows no deja abrirlo: eso no es un icono que no existe."""
    cfg = _cfg(tmp_path)
    with central_client(cfg, principal()) as client:
        client.app.state.central.icons.put("AKM", make_png())
        read, busy = Path.read_bytes, [PermissionError(13, "lo están cambiando")]

        def read_bytes(path: Path) -> bytes:
            if path.name == "akm.png" and busy:
                raise busy.pop()
            return read(path)

        monkeypatch.setattr(Path, "read_bytes", read_bytes)
        response = client.get("/api/icons/akm.png")
        assert (response.status_code, response.content) == (200, make_png())


def test_store_delete_returns_true_only_once(tmp_path: Path):
    store = IconStore(tmp_path / "icons")
    store.put("akm", PNG)
    assert store.delete("AKM") is True
    assert store.delete("akm") is False
    assert store.names() == []


# -- [central.icons] ---------------------------------------------------------


def test_config_without_table_disables_upload(tmp_path: Path):
    spec = central_config.load(make_central_config(tmp_path))
    assert spec.icons.upload_token_sha256 == ""
    assert spec.icons.upload_enabled is False


def test_config_reads_valid_hash(tmp_path: Path):
    spec = central_config.load(_cfg(tmp_path))
    assert spec.icons.upload_token_sha256 == UPLOAD_HASH
    assert spec.icons.upload_enabled is True


def test_config_unknown_key_is_config_error_without_echoing_values(tmp_path: Path):
    message = _error(
        make_central_config(
            tmp_path,
            central={"icons": {"token": "no-debe-salir"}},
        )
    )
    assert "claves desconocidas" in message
    assert "token" in message
    assert "no-debe-salir" not in message


@pytest.mark.parametrize(
    "bad_hash",
    ["abc", "z" * 64, UPLOAD_HASH.upper(), UPLOAD_HASH[:-1], UPLOAD_HASH + "a"],
)
def test_config_malformed_hash_is_config_error_without_echo(tmp_path: Path, bad_hash: str):
    message = _error(
        make_central_config(tmp_path, central={"icons": {"upload_token_sha256": bad_hash}})
    )
    assert "central.icons.upload_token_sha256" in message
    assert bad_hash not in message


# -- rutas -------------------------------------------------------------------


def test_upload_list_and_download_require_session_for_reads(tmp_path: Path):
    cfg = _cfg(tmp_path)
    with central_client(cfg, principal("players.view")) as ui:
        uploaded = ui.put(
            "/api/icons/AKM",
            content=PNG,
            headers=bearer(UPLOAD_TOKEN),
        )
        assert uploaded.status_code == 200, uploaded.text
        assert uploaded.json() == {"class": "akm", "bytes": len(PNG)}
        assert (cfg.data_dir / "icons" / "akm.png").read_bytes() == PNG

        listed = ui.get("/api/icons")
        assert listed.status_code == 200
        assert listed.json() == {"classes": ["akm"]}

        downloaded = ui.get("/api/icons/akm.png")
        assert downloaded.status_code == 200
        assert downloaded.content == PNG
        assert downloaded.headers["content-type"].startswith("image/png")
        assert downloaded.headers["cache-control"] == "private, max-age=86400"
        # El nombre se normaliza a minúsculas al pedirlo.
        assert ui.get("/api/icons/AKM.png").content == PNG
        assert ui.get("/api/icons/otro.png").status_code == 404
        assert ui.get("/api/icons/mal-nombre.png").status_code == 404


def test_reads_without_session_are_401(tmp_path: Path):
    cfg = _cfg(tmp_path)
    with central_client(cfg, principal("players.view")) as ui:
        assert ui.put(
            "/api/icons/akm", content=PNG, headers=bearer(UPLOAD_TOKEN)
        ).status_code == 200
    with central_client(cfg, None) as anon:
        assert anon.get("/api/icons").status_code == 401
        assert anon.get("/api/icons/akm.png").status_code == 401


def test_upload_returns_401_without_token_or_with_bad_token(tmp_path: Path):
    cfg = _cfg(tmp_path)
    with central_client(cfg, principal("players.view")) as ui:
        missing = ui.put("/api/icons/akm", content=PNG)
        bad = ui.put("/api/icons/akm", content=PNG, headers=bearer("otro-token"))
        bad_delete = ui.delete("/api/icons/akm", headers=bearer("otro-token"))
    assert missing.status_code == 401
    assert missing.json().get("detail", "") == ""
    assert bad.status_code == 401
    assert bad.json().get("detail", "") == ""
    assert bad_delete.status_code == 401
    assert bad_delete.json().get("detail", "") == ""


def test_session_cookie_is_not_a_credential_for_upload(tmp_path: Path):
    cfg = _cfg(tmp_path)
    with central_client(cfg, principal("players.view")) as ui:
        response = ui.put("/api/icons/akm", content=PNG)
    assert response.status_code == 401


def test_upload_without_token_configured_is_404(tmp_path: Path):
    cfg = _cfg(tmp_path, upload=False)
    with central_client(cfg, principal("players.view")) as ui:
        assert ui.put("/api/icons/akm", content=PNG, headers=bearer(UPLOAD_TOKEN)).status_code == 404
        assert ui.delete("/api/icons/akm", headers=bearer(UPLOAD_TOKEN)).status_code == 404
        # La lectura sigue funcionando.
        assert ui.get("/api/icons").status_code == 200
        assert ui.get("/api/icons").json() == {"classes": []}


def test_fake_png_is_422_and_invalid_name_is_422(tmp_path: Path):
    cfg = _cfg(tmp_path)
    with central_client(cfg, principal("players.view")) as ui:
        fake = ui.put("/api/icons/akm", content=b"no es un png", headers=bearer(UPLOAD_TOKEN))
        invalid = ui.put(
            "/api/icons/mal-nombre", content=PNG, headers=bearer(UPLOAD_TOKEN)
        )
        too_wide = ui.put(
            "/api/icons/akm",
            content=make_png(1025, 1),
            headers=bearer(UPLOAD_TOKEN),
        )
    assert fake.status_code == 422
    assert invalid.status_code == 422
    assert too_wide.status_code == 422
    assert not (cfg.data_dir / "icons" / "akm.png").exists()


def test_oversized_upload_is_413(tmp_path: Path):
    cfg = _cfg(tmp_path)
    oversized = PNG + b"\x00" * (MAX_ICON_BYTES - len(PNG) + 1)
    with central_client(cfg, principal("players.view")) as ui:
        response = ui.put(
            "/api/icons/akm", content=oversized, headers=bearer(UPLOAD_TOKEN)
        )
    assert response.status_code == 413
    assert not (cfg.data_dir / "icons" / "akm.png").exists()


def test_exact_max_size_upload_is_accepted(tmp_path: Path):
    cfg = _cfg(tmp_path)
    exact = PNG + b"\x00" * (MAX_ICON_BYTES - len(PNG))
    with central_client(cfg, principal("players.view")) as ui:
        response = ui.put(
            "/api/icons/akm", content=exact, headers=bearer(UPLOAD_TOKEN)
        )
    assert response.status_code == 200, response.text
    assert response.json() == {"class": "akm", "bytes": MAX_ICON_BYTES}


def test_delete_returns_204_then_404(tmp_path: Path):
    cfg = _cfg(tmp_path)
    with central_client(cfg, principal("players.view")) as ui:
        ui.put("/api/icons/akm", content=PNG, headers=bearer(UPLOAD_TOKEN))
        first = ui.delete("/api/icons/AKM", headers=bearer(UPLOAD_TOKEN))
        second = ui.delete("/api/icons/akm", headers=bearer(UPLOAD_TOKEN))
        invalid = ui.delete("/api/icons/mal-nombre", headers=bearer(UPLOAD_TOKEN))
        listed = ui.get("/api/icons")
        downloaded = ui.get("/api/icons/akm.png")
    assert first.status_code == 204
    assert second.status_code == 404
    assert invalid.status_code == 404
    assert listed.json() == {"classes": []}
    assert downloaded.status_code == 404


def test_upload_does_not_hand_out_csrf_cookie(tmp_path: Path):
    cfg = _cfg(tmp_path)
    with central_client(cfg, None) as client:
        response = client.put(
            "/api/icons/akm", content=PNG, headers=bearer(UPLOAD_TOKEN)
        )
    assert response.status_code == 200
    assert "set-cookie" not in {key.lower() for key in response.headers}
