# Plan final: el inventario real del jugador, leído de `players.db`

Síntesis del council del 2026-12-13 (Fable, Astra, Neon y DeepSeek). Los planes de cada uno están en `out/PLAN-*.md`. Este documento manda donde discrepen, y cada decisión dice quién la sostenía.

**Rutas.** Las rutas de código son del repo SimpleGroupPanel, rama `feat/inventory-playersdb`, cortada de `feat/v2.0-f1` en e667e7c.

**Contrato y fixtures.** El contrato está en §3. Los fixtures `tests/fixtures/inventory_db/*.json` ya están escritos en la rama y son la **interfaz congelada**. Si alguno de los dos implementadores necesita cambiarla, se para y lo avisa; no la cambia por su cuenta.

## 1. Arquitectura (4/4)

- **El agente hace todo el trabajo con ficheros:** catálogo, lectura de `players.db` y cruce.
  - El central solo autoriza y reenvía. El front solo pinta.
  - El UID del jugador y el blob nunca salen del agente.
  - El documento **no lleva posición del jugador** (Fable y Astra). Así `scrub_positions` no tiene nada que quitar.
- **Se reutilizan la orden `inventory_photo` y `GET /api/servers/{id}/players/{steam64}/inventory`** (Neon, Astra y DeepSeek; 3/4). No hay orden ni ruta nueva.
  - En `sgpanel/agent/commands.py:474-501`, `_execute_inventory` prueba primero `players.db`. Si falla o no está configurado, cae a la foto del mod de siempre (`inventorysource.read_photo`).
  - La foto del mod **no se retira** en esta entrega (3/4; Astra proponía retirarla). Su recorte queda para después, como ya estaba decidido.
  - El envoltorio del GET no cambia (`sgpanel/central/routes.py:619-628`):
    - `photo` = el documento §3;
    - `source_mod = "players.db"`;
    - `taken_at = saved.saved_at`;
    - `can_refresh = false`.
- **Validación:** módulo nuevo `sgpanel/inventory_db.py`, con `validate_doc(doc) -> int` (número de nodos) y esquema cerrado.
  - Se aplica en todos los sitios donde hoy se valida la foto (`sgpanel/card.py:222,246`, `sgpanel/sources/inventorysource.py:328`, `sgpanel/sources/snapshots.py:99`, `sgpanel/inventory.py:609`), repartiendo por `doc.get("schema") == 2`.
  - El esquema 1 (la foto del mod) sigue intacto.
- **Lectura de la base:** `connect_readonly` (`sgpanel/sources/playersdb.py:34-43`) y una transacción corta con `SELECT Alive, Data FROM Players WHERE UID=?` (Fable y Astra).
  - Sin `backup()` de la base entera: Neon y DeepSeek lo proponían, pero leer una fila ya es coherente y no copia megas cada 3 min.
  - Ante `busy`/`locked`, un reintento a los 200 ms; después, `status:"error"` con `detail` acotado.
  - No se usa `read_db` de la skill, que exige una copia inmutable sin `-wal`.
- **El lector** es una copia literal de la skill (`skills/dayz-playersdb/tools/playersdb_blob.py` del Pack, PR #273), en `sgpanel/sources/playersdb_blob.py`.
  - La cabecera lleva su procedencia y su sha256.
  - Lleva también sus 63 tests (4/4).
  - No se reescribe.
- **El UID** sale de `identity.steam64_to_uid` (`sgpanel/identity.py:35-39`).
- **Cadencia:**
  - el catálogo se construye al arrancar el agente, en un hilo aparte, sin bloquear `/healthz`;
  - en cada orden se revalida con un `stat` de los PBO;
  - el front pide al abrir la ficha y cada 180 s mientras está visible.

## 2. Catálogo (4/4 en lo esencial)

- **Python puro, sin dependencias nuevas.**
  - `sgpanel/catalog/pbo.py`: lee la cabecera `Vers` y la tabla, hace `seek` solo al miembro `config.bin`/`config.cpp`, descomprime `Cprs` con LZSS y acota la salida.
  - `sgpanel/catalog/rap.py`: lee la firma `\0raP`. Si falta, prueba el LZSS relativo de pboProject. Tipos de entrada: clase 0, escalar 1, array 2, extern 3, delete 4 y `+=` 5.
  - `sgpanel/catalog/cfgtext.py`: parser mínimo de `config.cpp` sin preprocesador. Con `#include` o `#define`, el addon se marca `partial`.
  - **Implementación propia.** `CympakHardLife/DayZ-Override-Builder` (MIT) es la referencia de formato. Si se porta algún trozo, va con atribución MIT en la cabecera. De rats.com.pl y mortany no se copia nada (no tienen licencia).
  - Un PBO ilegible no aborta: va a `catalog.unreadable` y sus clases salen como desconocidas.
- **Vanilla:** `<server_dir>/dta/bin.pbo` y `<server_dir>/Addons/*.pbo`. **Nunca `P:\DZ`**: 7 de 120 propiedades difieren, como las botas 4×2 → 3×2 o las mochilas de 3 → 4 ranuras.
- **Lista de mods**, por orden de fuente:
  1. Línea de comandos del proceso `DayZServer_x64.exe` que corre desde `server_dir` (`-mod=` y después `-serverMod=`), leída con `Get-CimInstance Win32_Process` (Fable). Es lo que está cargado de verdad.
  2. Clave nueva `[dayz] mods = ["@A","@B"]`.
  3. Si no hay ninguna de las dos, solo vanilla y `mods_source:"none"` visible en la UI.

  **Nunca se recorren todos los `@*`** (3/4): podrían estar inactivos. Las rutas de `-mod` pueden ser relativas a `server_dir`, absolutas o ir separadas por `;`. Se leen los PBO de `<mod>/addons/*.pbo`, sin distinguir mayúsculas.
- **Mezcla e imitación del motor:**
  1. `CfgPatches` de cada config: nombres de patch y `requiredAddons`.
  2. Orden topológico estable (Kahn) por `requiredAddons`, desempatando por el orden de la lista de mods y después por la ruta. Un ciclo o un requisito ausente se registra y cae a ese orden.
  3. Se aplica en orden sobre un árbol **sin resolver** de `CfgVehicles`, `CfgWeapons` y `CfgMagazines`, sin distinguir mayúsculas y conservando el nombre canónico.
     - Una reapertura pisa propiedad a propiedad, incluidos los arrays vacíos.
     - `+=` concatena con el valor heredado.
     - `delete` borra.
  4. Se resuelve al final, subiendo por los padres con memo y corte de ciclos. Así un mod que cambia una base afecta a las vanilla derivadas.
  5. **Rejilla:** `itemsCargoSize` directo o `Cargo.itemsCargoSize`, el declarado más cerca en la cadena; la subclase `Cargo` también se hereda. Si los dos están en el mismo nivel, gana el directo y se marca `cargo_ambiguous`, sin verificar en partida.
  6. Se extraen `itemSize`, rejilla, `attachments[]`, `inventorySlot[]`, `varQuantityMax` y `displayName` cuando es literal; los `$STR_` no se resuelven en v1.
- **En disco** (`<data_dir>/catalog/`):
  - `addon-<sha256 del miembro config>.json`: parseado sin resolver. Es inmutable y es la base vanilla fija.
  - `effective-<huella>.json`: el catálogo resuelto. Huella = sha256 de la lista ordenada `(pbo, sha256 del config)` más la revisión del lector.
  - Invalidación barata por `(ruta, tamaño, mtime_ns)`: solo se rehashea lo que cambió.
  - Escritura atómica (`.tmp` + `os.replace`).
- **Clase desconocida:** el nodo y sus hijos se conservan, con `known:false`, `size:null` y `slots:null`.
  - Si tiene hijos en carga, su rejilla es la caja mínima que los contiene (`grid.source:"inferred"`, límite inferior).
  - Nunca se inventa un 1×1.
  - Las clases que faltan se anotan en `catalog/misses.json`.

## 3. Contrato de datos (esquema 2, congelado)

**Árbol plano con índices** (Astra). Motivo medido: un árbol anidado de 20 niveles ya rompe el `MAX_JSON_DEPTH` de 40 del validador actual (`sgpanel/inventory.py:36-45`). Con índices, la profundidad del JSON es constante y **no hace falta ningún tope arbitrario**: el único límite es el del lector, 32 niveles y 4096 objetos, que fija el formato.

Para el contenido de cada nodo se toman los campos de Fable.

```text
doc = {
  schema: 2, source: "players.db", steam64, status, detail, read_at,
  saved:   {saved_at|null, precision_s|null, db_mtime, alive, storage_version},
  catalog: {state, fingerprint|null, mods_source, mods[], unreadable[], unknown_classes[]},
  roots: [idx...], nodes: [node...]
}
status  ∈ ok | partial | no_row | no_data | catalog_building | error
catalog.state ∈ ready | building | error ;  mods_source ∈ process | config | none
node = {
  id, class, display_name|null, known, mod|null,
  at: {kind:"slot", slot} | {kind:"cargo", col, row, flip},
  size:[w,h]|null (config, sin girar), span:[w,h]|null (lo que se pinta), fits:bool|null,
  grid: {w,h,source:"catalog"|"inferred"}|null, slots:[nombre...]|null,
  health:   {value|null, level, explicit}|null,
  quantity: {value, max|null, approx}|null, liquid: {code, name|null}|null,
  flags:[...], children:[idx...]
}
level ∈ pristine | worn | damaged | badly_damaged | ruined | unknown
flags ∈ unknown_class | state_unreadable | cargo_ambiguous | grid_inferred | out_of_grid | quantity_scale_unknown
```

Reglas:
- **Raíces y hijos:**
  - `roots` y `children` indexan `nodes` desde 0.
  - El validador exige que cada nodo cuelgue de un único padre o de `roots`, sin ciclos, y que `id` sea único.
  - La profundidad efectiva es como mucho 32.
- **Ranura y celda:**
  - `at.slot` es literal del blob: `HND` = manos, y las ranuras de mods se conservan.
  - `col`/`row` empiezan en 0.
  - `span` = `size` intercambiado si `flip`.
  - `fits` = cabe en la rejilla del padre. Si es `false`, la UI lo saca a la bandeja «Fuera de rejilla» y añade `out_of_grid`.
- **`id`:** el `id_candidate` del lector (16 bytes en hex). Identifica el objeto y mantiene abiertos los popups entre refrescos.
- **Salud:**
  - `c9` → `u16/65535` y `c7` → 0.
  - Bloque ausente → `value:null`, `level:"unknown"` y `explicit:false`: es compatible con salud 1, pero no lo demuestra.
  - Niveles con los cortes de `app.js:2129-2131`: 0 ruined, ≤0.3 badly_damaged, ≤0.5 damaged, ≤0.7 worn, >0.7 pristine.
- **Cantidad:**
  - Solo si es numérica.
  - `approx:true` si `|q−round(q)|>0.01`, como una botella llena que guarda 999,9999.
  - Etiqueta `c8` → `flags:["quantity_scale_unknown"]` y `quantity:null`.
- **Líquido:** 0 ninguno, 512 agua, 8192 gasolina; otro código viaja como número.
- **Fuera en v1:** munición, congelación y putrefacción, porque no se probaron.
- **`saved.saved_at` (Fable, con la honestidad de Astra):**
  - Un vigía del agente comprueba cada `publish_seconds`, 5 s por defecto, si cambió el mtime de `players.db` o de su `-wal`.
  - Si cambió, hashea las filas **de los jugadores conectados** y apunta el instante en que cambió cada una. Ese es `saved_at`, con `precision_s` igual al periodo.
  - Si el vigía no ha visto el cambio (agente recién arrancado, jugador desconectado), `saved_at:null` y la UI dice «guardado antes de hh:mm» usando `db_mtime`.
  - **Nunca se usa el mtime de la base como fecha de un jugador** (3/4): es de todos.
- **Envoltorio:** el documento va en `data.photo`. El resto de `data` lleva `source_mod`, `taken_at` y `can_refresh`, como hoy. El tope de 4 MiB por lote del canal agente → central (`sgpanel/central/api_agent.py:33-34`) se respeta: un resultado que no cabe se rechaza con error, sin truncarlo.

## 4. UI (Astra, front)

- **Ficheros nuevos** `sgpanel/static/inventory-db.js` (`window.SGInventoryDb.{mount,dispose}`) e `inventory-db.css`, con prefijo de clases `invdb-`.
  - Se sirven con dos rutas autenticadas, calcadas de `sgpanel/routes/auth_pages.py:188-195`, y dos etiquetas junto a `index.html:9-10`.
- **En `app.js`, solo el enganche** en `mountLoadout` y `disposeLoadout` (`app.js:2307-2335`, y las llamadas de `:1694,1735`):
  - si el GET trae `photo.schema === 2`, pinta `SGInventoryDb`;
  - si no, el visor de siempre.
  - Nada en Bans, `/identity` ni `/api/cftools/banlist`: otra sesión está ahí.
- **Izquierda:** la silueta `#loadout-survivor` (`index.html:1749`) con las ranuras vanilla en posición anatómica:
  - Headgear, Mask, Eyewear, Shoulder, Melee, Body, Vest, Armband, Gloves, Hips, Legs, Feet, Back;
  - `HND` destacada abajo;
  - «Otras ranuras» para las de mods, con su nombre literal.
- **Derecha:**
  - Una sección por cada objeto equipado con rejilla o accesorios, incluso vacía, en orden fijo: manos, hombros, chaleco, cuerpo, cinturón, piernas, espalda, resto.
  - Cabecera con nombre y `w×h`, fila de ranuras de accesorios (las de `slots`, ocupadas o vacías) y la rejilla.
- **Rejilla a escala real:**
  - celda fija (`--invdb-cell: 36px`), CSS grid con `span`;
  - posiciones aplicadas por CSSOM, como `positionGear`, sin `style` inline, porque la CSP es `default-src 'self'`;
  - objeto girado con `↻`;
  - desconocido: baldosa rayada con «?» en su celda;
  - rejilla inferida: borde discontinuo y «tamaño mínimo estimado».
- **Popup recursivo** (Fable y Neon: ventanas no modales, más parecido al vanilla que un diálogo modal):
  - Se abre con doble clic, Enter o el botón «Abrir» (táctil) en cualquier nodo con `grid`, `slots` o hijos.
  - Es una ventana flotante dentro de la ficha, con el mismo componente rejilla + accesorios y una miga de pan («Mochila › Botiquín»).
  - Las ventanas se apilan en cascada (+24 px, acotado al viewport), se arrastran por la barra y la enfocada sube al frente.
  - Una sola ventana por `id`: reabrir enfoca la existente.
  - Escape cierra la de arriba; cerrar un padre cierra sus hijos.
  - **Sin límite de profundidad propio:** el lector ya acota a 32.
  - En móvil, pila a pantalla completa con «Atrás».
  - Tras un refresco, una ventana cuyo `id` ya no existe se cierra con aviso.
- **Iconos:**
  - No hay iconos del juego. Cada baldosa lleva un glifo de categoría (los SVG que ya hay en `gearPaths`, ampliables con glifos propios), un nombre legible ajustado al tamaño y un tinte por categoría.
  - El classname exacto va en el tooltip.
  - La forma real del objeto es su rectángulo en la rejilla.
- **Estado:**
  - Símbolo + texto, nunca solo color.
  - `explicit:false` → «Estado no guardado», en tono neutro.
  - Cantidad, con `≈` si `approx`, y líquido.
- **Sello:**
  - «Guardado hace N min», recalculado cada 30 s, con la hora UTC en `title`.
  - Nunca «en vivo».
  - Avisos visibles cuando:
    - `status:partial`;
    - `catalog.state != ready`;
    - `mods_source:none`;
    - `unreadable` no está vacío;
    - hay clases desconocidas.
- **Refresco:** cada 180 s mientras la ficha está visible, en pausa con `document.hidden`. Al desmontar se cancelan las peticiones y los temporizadores.
- **Accesibilidad:**
  - baldosas `<button>` con `aria-label` completo (clase, ranura, posición, tamaño, estado y cantidad);
  - rejillas `role="group"`;
  - ventanas `role="dialog"` con `aria-modal="false"`, título y foco que vuelve a quien las abrió;
  - `prefers-reduced-motion`;
  - modo claro y oscuro con los tokens existentes.

## 5. Pruebas

**Back** (pytest, sin datos reales):
- **`pbo.py` y `rap.py`:** PBO sintéticos generados por `tests/pbofake.py`, un rapificador de test con `Cprs` y LZSS relativo. PBO truncado → `unreadable`.
- **Herencia y `Cargo`:**
  - AKM 8×3;
  - `TShirt_ColorBase` 3×2 con rejilla 3×3, heredada por `TShirt_White`;
  - `MountainBag_ColorBase` 5×7, rejilla 7×8 y 4 ranuras;
  - `Barrel_ColorBase` con `class Cargo`;
  - hija que hereda el `Cargo` del padre.
- **Mods:**
  - override de un tamaño vanilla;
  - override de una base que cambia a sus derivadas;
  - objeto nuevo que hereda de vanilla;
  - `+=` en `attachments`;
  - **A y B pisan la misma clase:** gana el orden de `requiredAddons`, aunque `-mod` las liste al revés; sin dependencia gana el orden de la lista;
  - ciclo → orden de la lista y aviso.
- **Caché:** con la misma huella no se reparsea (contador de llamadas); cambiar un PBO solo reparsea ese addon.
- **Instalación real** (se salta sin `SGPANEL_DAYZ_DIR`): AKM, TShirt_White, MountainBag_Green, Barrel_Green y **AthleticShoes 3×2**, contra los PBO instalados.
- **Blob → documento:** con los constructores de `tests/examples.py` de la skill.
  - Tres niveles anidados.
  - Giro, con `span` intercambiado.
  - Clase desconocida con hijos, que da rejilla inferida.
  - Salud `c7`, `c9` y ausente.
  - Cantidad `ca` y `c8`.
  - `unsupported` → `partial`.
  - Debe reproducir **exactamente** `tests/fixtures/inventory_db/nested.json` cuando se construye con el catálogo de prueba `tests/fixtures/inventory_db/catalog_min.json`.
- **Agente:**
  - `players.db` sintético con WAL y una escritura concurrente;
  - `no_row` y `no_data`;
  - busy con reintento;
  - UID de `76561190000000001`;
  - caída a la foto del mod;
  - la suite existente sigue en verde.
- **Central:**
  - `validate_doc`: esquema cerrado, índices, ciclos y doble padre rechazados;
  - el reparto por `schema`;
  - 403 sin `inventory.view`.

**Front:** los fixtures `nested.json`, `partial.json` y `empty.json` cargados en un stub. Capturas en claro y oscuro de:
- la rejilla;
- un popup de tercer nivel abierto y cerrado solo con teclado;
- desconocidos y fuera de rejilla;
- caída al visor antiguo con un documento de esquema 1.

**Partida real, con OK del dueño:**
- servidor con un mod de overrides: 10 clases pisadas y 10 nuevas contra el motor;
- caso `Cargo` frente a `itemsCargoSize` directo;
- arma con cargador;
- `saved_at` contra el reloj.

## 6. Reparto e interfaz congelada

- **Congelado (escrito por la sesión que orquesta antes de lanzar):**
  - este §3;
  - `tests/fixtures/inventory_db/{nested,partial,empty}.json`;
  - `tests/fixtures/inventory_db/catalog_min.json`;
  - `window.SGInventoryDb.{mount(node, steam, fetchJson), dispose(node)}`.
- **Back (DeepSeek):**
  - B1 catálogo: `pbo`, `rap`, `cfgtext`, `merge` y `store`.
  - B2 lector + `inventory_db.py` (constructor y `validate_doc`).
  - B3 cableado en el agente y el central, la lista de mods y el vigía.
  - Done-when: todos los tests de §5 back en verde, más la suite completa del repo.
- **Front (Astra):**
  - F1 `inventory-db.js`/`.css` con disposición, rejillas y estado.
  - F2 popups y teclado.
  - F3 enganche en `app.js`/`index.html`.
  - Done-when:
    - las capturas de §5 front;
    - `git diff sgpanel/static/app.js` limitado al enganche;
    - el JS pasa `node --check`.
- **Neon revisa lo que los tests no prueban:** la mezcla frente al motor, la accesibilidad y la fidelidad vanilla de la UI. Como mucho 2 rondas; solo bloquea un P0/P1 con repro.

## 7. Riesgos y decisiones abiertas

1. **PBO de mods ofuscados o con macros** → `unreadable`/`partial` visibles. Se mide la cobertura por servidor antes de pensar en otra vía.
2. **Que la mezcla no coincida con el motor** → la UI dice «tamaños según config» hasta que la partida (a)-(b) lo confirme.
3. **La cuenta del agente no puede leer la línea de comandos del proceso** → se cae a `[dayz] mods` y se documenta en la instalación.
4. **El vigía de guardados lee filas cada 5 s** → solo las de los conectados y solo si cambió el mtime. Si molesta, `saved_at` queda en null y la UI usa «antes de hh:mm».
5. **La foto del mod** sigue como reserva. Se decide retirarla tras usar el inventario nuevo en real.
