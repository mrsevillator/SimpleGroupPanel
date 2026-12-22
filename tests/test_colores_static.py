"""Los colores del panel tienen que verse en Safari 16.4 (iPhone con iOS 16).

`light-dark()` llegó a Safari en la 17.5. Sin ella la paleta entera queda vacía y el panel sale con
texto negro sobre un fondo casi negro. Cada color se escribe `var(--light, claro) var(--dark, oscuro)`;
los dos interruptores están al principio de `login.css`.
"""

from __future__ import annotations

from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "sgpanel" / "static"


def test_ningun_estatico_usa_light_dark():
    usan = [
        path.name
        for path in sorted(STATIC.iterdir())
        if path.suffix in {".css", ".js", ".html"} and "light-dark(" in path.read_text(encoding="utf-8")
    ]
    assert not usan, f"usa var(--light, claro) var(--dark, oscuro) en vez de light-dark(): {usan}"


def test_cada_color_claro_lleva_su_oscuro():
    for path in sorted(STATIC.glob("*.css")):
        css = path.read_text(encoding="utf-8")
        assert css.count("var(--light, ") == css.count(") var(--dark, "), path.name
