"""El logo es un enlace al inicio. En el móvil está oculto, y las reglas de los enlaces no pueden destaparlo."""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "sgpanel" / "static"


def test_logo_links_home() -> None:
    assert '<a class="brand" href="/"' in (STATIC / "index.html").read_text(encoding="utf-8")


def test_link_rules_keep_the_logo_hidden_on_phones() -> None:
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "app.css").read_text(encoding="utf-8"), flags=re.S)
    selectors = re.findall(r"([^{}]*\ba\[href\][^{}]*)\{[^{}]*\bdisplay\s*:", css)
    assert selectors
    for selector in selectors:
        assert ".brand" in selector, f"destapa el logo en el móvil: {selector.strip()}"
