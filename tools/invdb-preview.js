// Servir desde la raíz del worktree. Sin parámetros se montan las tres fichas.
(async () => {
  "use strict";
  const params = new URLSearchParams(location.search);
  const main = document.querySelector("main");
  if (["light", "dark"].includes(params.get("theme"))) {
    document.documentElement.style.colorScheme = params.get("theme");
  }
  const html = await (await fetch("../sgpanel/static/index.html")).text();
  const panel = new DOMParser().parseFromString(html, "text/html");
  document.querySelector("defs").append(panel.getElementById("loadout-side"), panel.getElementById("loadout-survivor"));
  for (const fixture of ["nested", "partial", "empty"]) {
    if (params.has("fixture") && params.get("fixture") !== fixture) continue;
    const node = document.createElement("section");
    node.id = fixture;
    main.append(node);
    const url = "../tests/fixtures/inventory_db/" + fixture + ".json";
    const first = await (await fetch(url)).json();
    let cached = first;
    window.SGInventoryDb.mount(node, first.steam64, async signal => {
      const photo = cached || await (await fetch(url, { signal })).json();
      cached = null;
      return { steam64: photo.steam64, photo, source_mod: photo.source, taken_at: photo.saved.saved_at, can_refresh: false };
    });
  }
})().catch(error => {
  document.querySelector("main").textContent = "No se pudo cargar la vista previa. " + error.message;
});
