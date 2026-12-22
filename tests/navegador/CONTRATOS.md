# Contratos de la interfaz

Lo que tiene que hacer el panel (`sgpanel/static/`), visto desde un navegador. Cada parte tiene su prueba en esta carpeta, y cada punto (R1, G3, P12…) da
nombre a la parte de la prueba que lo comprueba. Donde se da un `id` o un atributo, es obligatorio: la prueba lo busca. El aspecto es libre. Todo va en modo
central (hay servidores: `/api/servers/{id}/…`). Un cambio de interfaz que cambie un punto a propósito lo cambia aquí y en su prueba, en la misma PR.

Las medidas de «hoy» y «antes» son de cuando se escribió cada parte, en diciembre de 2026: dicen de dónde se partía.

Reglas comunes:
- Las horas van en la hora local del navegador dentro de `<time datetime title>`, con la hora UTC en el `title` (`localTime()`).
- Todo texto que venga del servidor o de un jugador se escapa. Los nombres los eligen los jugadores: pueden traer `<img onerror>`.
- Todo se maneja también con teclado, el foco se ve y vuelve a donde estaba al cerrar algo.
- Nada nuevo se pide si la cuenta no tiene el permiso.
- **Suelo de navegador: Safari 16.4** (iPhone con iOS 16). Nada de `light-dark()`, `URLSearchParams.size`, `AbortSignal.any` sin alternativa ni
  `text-decoration` con varios valores. La puerta se pasa dos veces, una imitando a ese Safari.

## 1. Refresco (`refresco.cjs`)

Hoy un cambio tarda en verse hasta 15 s más de lo necesario, y una petición que se queda colgada deja el panel sin refrescar hasta recargar.

- **R1. Una petición colgada no para el panel.** Si `/api/me`, `/api/servers`, `/state` o `/map` no contestan nunca, a los 45 s como mucho el panel ha vuelto a
  pedir lo mismo y enseña lo nuevo. Las órdenes (`POST`, `PUT`, `DELETE`) no se cortan: pueden tardar.
- **R2. Al volver, refresca.** Cuando la pestaña vuelve a verse (`visibilitychange`) o vuelve la red (`online`), pide `/state` en menos de 1 s, y `/map` si el mapa está
  abierto.
- **R3. Sigue a la foto.** El panel ya pide `/api/servers` cada 5 s. Cuando ahí cambia `last_snapshot_at` del servidor elegido, pide `/state` en menos de 1 s, y `/map` si el
  mapa está abierto. Si no cambia, sigue el ritmo de siempre (cada 15 s): sin fotos nuevas no hay peticiones de más. Nunca hay dos `/state` a la vez.
- **R4. Un fallo suelto no vacía la pantalla.** Si falla un `/state` (red, tiempo o 5xx), la lista de jugadores sigue ahí y `#state-error` avisa de que los datos no se han
  podido actualizar y de cuánto hace de los que se ven. Lo mismo con un `/map`: los marcadores siguen y `#map-status` avisa. Si pasan más de 60 s sin una respuesta
  buena, se vacía como hoy («No se pudo cargar el directorio.»). Con 401, 403 o 404, o al cambiar de servidor, también como hoy y al momento.
- **R5. Posición en vivo.** `/state` trae `live_position: [x, z, altura] | null` en cada jugador. En Jugadores, la columna «Posición» usa esa, y si es `null`, la del último evento. En la
  ficha, el apartado de la posición dice «En vivo» cuando lo es y, si no, que es la del último evento.
- **R6. Mapa.** `/map` trae `live: true|false` en cada jugador. En vivo: la etiqueta del marcador y la lista lateral dicen «En vivo», sin «Último registro hace…». Si no: «hace X»
  con `age_seconds`. La nota de las capas ya no puede decir que todos van con la última posición ADM.
- **R7. Ligero.** Un refresco no repinta lo que no está a la vista: con otra sección abierta, las tablas de Jugadores y de Grupos no se tocan, y al abrirlas salen ya con lo último. Si lo que llega es igual
  que lo que hay, no se repinta nada.

## 2. Grupos (`grupos.cjs`)

Datos: `/state` trae `groups[]` (`id, name, leader_uid, leader_name, members[{steam64, name, online}], member_count, members_online, tier, flag_expires_at, …`) y cada jugador
`group_id` y `group_name`. `GET /api/servers/{id}/group-history?group_id=&steam64=&before=&limit=` contesta `{server_id, started_at, items, next_before}`, del más nuevo al más
viejo; cada elemento: `id, at (ISO), not_before (ISO o null), kind, group_id, group_name, steam64, name, data`.

| `kind` | `data` | qué cuenta |
|---|---|---|
| `first_seen` | `tier, leader: {steam64, name}, members: [{steam64, name}], flag_expires_at` (ISO o null) | el grupo ya existía cuando el panel empezó a mirar |
| `created` | igual | alguien (`name`) puso la bandera y creó el grupo |
| `dissolved` | `tier, leader, members` (con la misma forma) | el grupo ha desaparecido |
| `joined`, `left` | `{}` | `name` entró o salió |
| `leader` | `from: {steam64, name}` | `name` es el líder nuevo |
| `renamed` | `from, to` | cambio de nombre |
| `tier` | `from, to` | la bandera sube o baja de nivel |
| `flag_raised`, `flag_lowered` | `from, to` (ISO) | subieron o bajaron la bandera; `to` es cuándo caduca ahora |

- **G1. Del jugador a su grupo.** En Jugadores y en la ficha de un jugador, el nombre del grupo es un botón `[data-group-card="<id>"]` que abre la ficha del grupo (`#detail` con «Ficha de
  grupo»). Si ese grupo no está en `groups[]`, es texto normal.
- **G2. Buscar.** `#group-query` (`type=search`, con etiqueta «Buscar grupo o jugador») filtra `#groups-body` mientras se escribe, sin distinguir mayúsculas ni acentos, por nombre o id del grupo y por
  nombre o Steam64 de cualquier miembro. Si el grupo sale por un miembro y no por su nombre, la fila dice qué miembro coincide. `#groups-count` dice cuántos se ven de
  cuántos hay. Escape vacía la búsqueda. Sin resultados: «Ningún grupo coincide con la búsqueda.». El filtro sigue puesto cuando llegan datos nuevos.
- **G3. Historial en la ficha del grupo.** `#group-history` con sus cambios (`group_id`), cada uno con su hora, un texto claro en español y los jugadores como enlaces a su ficha. `#group-history-more` pide
  la página siguiente con `before=<next_before>` y añade sin repetir; sin más páginas, no está. Un refresco del panel no lo vacía ni cierra lo ya cargado.
- **G4. Historial del servidor.** En la vista Grupos, tarjeta `#groups-history` con los cambios de todos los grupos y `#groups-history-more`. El nombre del grupo abre su ficha también si ya no existe: entonces la
  ficha enseña su nombre, «Grupo disuelto» y su historial. La búsqueda de G2 también filtra esta lista entre lo cargado. Los `first_seen` del mismo
  momento van juntos en una sola entrada que dice cuántos grupos había y los enseña al desplegarla (`<details>`). Cada cambio, aquí y en la ficha,
  es un elemento con `data-event-id` y `data-kind`.
- **G5. Hora aproximada.** Con `not_before`, el cambio pudo ser en cualquier momento entre las dos horas: se enseñan las dos («entre … y …»).
- **G6. Vacío y error.** Sin elementos: que no hay cambios y desde cuándo se miran (`started_at`, si lo hay). Si falla: aviso y un botón para reintentar.
- **G7. Alerta nueva.** La regla `group_online_limit` se llama «Máximo de jugadores por grupo» en la bandeja y en el detalle. Su `evidence` trae `group_id, group_name, limit, minutes, online, peak, since (epoch),
  checked_at, members[{steam64, name}]`: el detalle enseña conectados y máximo permitido, desde cuándo, el pico y los miembros con enlace a su ficha. El grupo de la
  incidencia abre su ficha.

## 3. Historia de un jugador en el mapa (`historia.cjs`)

Datos: `GET /api/servers/{id}/players/{steam64}/history?since=&until=` (permiso `map.view`; horas en epoch, segundos):

```
{"server_id", "steam64", "name", "retention_days", "since", "until", "track_since", "truncated",
 "sessions": [{"start", "end" (null = sigue dentro), "start_known", "end_known", "kills", "deaths"}],   la más nueva primero, siempre todas
 "track": [[t, x, z]],                                                                            en orden de tiempo, solo la ventana pedida
 "events": [{"t", "kind", "category", "role": "self"|"killer", "important", "text", "pos": [x, z]|null, "other"?: {"steam64", "name"}, "group"?: {"id", "name"}, "incident_id"?}]}
```

Sin `since` ni `until` devuelve la última sesión.

- **H1. Al pulsar un jugador en el mapa** sale `#player-menu` junto a él, con su nombre y dos botones: `[data-player-action="card"]` «Ver ficha» y `[data-player-action="history"]` «Ver historia». Se cierra con
  Escape (el foco vuelve al marcador), al pulsar fuera y al elegir. Sin Steam64 no hay menú: sale la etiqueta, como hoy. Si la cuenta no puede abrir fichas, solo «Ver
  historia». Las banderas siguen abriendo su grupo directamente.
- **H2. También desde la ficha** del jugador, con un botón `[data-player-action="history"]` que lleva al mapa, solo con `map.view`.
- **H3. Modo historia.** `#map-history` sustituye al lateral de eventos y jugadores. Lleva el nombre del jugador, `#history-exit` para salir (también con Escape) y la lista `#history-sessions`: un botón por
  sesión con su fecha, horas, duración, bajas y muertes, y «En curso» si `end` es `null`. Con `start_known` o `end_known` en `false`, la hora va marcada como aproximada. La primera sale
  elegida (`aria-current="true"`). Arriba, `[data-session="all"]` «Todas» enseña los días guardados de golpe.
- **H4. Elegir una sesión** pide su ventana (`since=start&until=end`, sin `until` si sigue abierta) y enseña su recorrido y sus eventos. «Todas» pide desde el principio de la sesión más vieja. Si se eligen
  dos seguidas, manda la última, conteste cuando conteste.
- **H5. Recorrido.** Se dibuja en `<canvas id="history-route">`, encima del terreno y debajo de los marcadores, y sigue al mapa al mover y acercar. Entre dos puntos con más de 10 minutos de hueco no hay línea. Se
  distinguen el principio y el final. Al elegir una sesión, el mapa encuadra su recorrido.
- **H6. Eventos marcados.** Los importantes con posición son botones `.history-mark` sobre el mapa, con su texto como etiqueta. `#history-events` los lista con hora, texto e icono; al pulsar uno, el mapa va a su
  posición y el cursor de tiempo a su hora. `#history-important` (casilla, puesta de entrada) deja solo los importantes en la lista. Con «Todas» y muchos eventos la lista no
  puede bloquear la página.
- **H7. Cursor de tiempo.** `#history-time` (`type=range`) recorre la ventana. Al moverlo, `#history-cursor` marca en el mapa dónde estaba, y `#history-moment` dice la hora local. Entre dos puntos seguidos la
  posición es la intermedia; en un hueco, la última conocida.
- **H8. Lo demás no estorba.** En modo historia no se ven los demás jugadores ni las banderas, y el refresco del panel no cambia ni la cámara ni lo elegido. Al salir vuelve todo: capas, cámara y lateral.
- **H9. Sin datos.** Sin sesiones: que no hay actividad en los últimos `retention_days` días. Con sesión pero sin recorrido: que el recorrido se guarda desde `track_since` o desde la actualización del
  panel. Con `truncated`: que faltan eventos y cuáles se ven. Si falla: aviso y reintentar.

## 4. Móvil (`movil.cjs`; M5 y M6, en `mapa.cjs`; M8, en `mapa_peso.cjs`), a 360, 390 y 430 px de ancho y pantalla táctil

Hoy la cabecera ocupa 228 px de 844, y las 15 secciones van en una tira que hay que arrastrar.

- **M1. Cabecera corta.** Lo fijo de arriba mide como mucho 64 px, y el título de la sección empieza antes de los 90. A la vista: servidor elegido con su estado, buscar e incidencias abiertas (con su número).
- **M2. Secciones a mano.** Barra fija abajo `#mobile-nav` con las cuatro más usadas que la cuenta puede ver (Jugadores, Mapa, Incidencias y Chat; si falta alguna, la siguiente) y `#mobile-more` «Más», que abre
  `#mobile-sections` con **todas** las secciones permitidas y, aparte, cuenta, tema, salud del servidor, actualizar y salir. Cada botón de sección, en los dos sitios, lleva
  `data-view="<nombre>"` (el del `id` de su pestaña: `nav-players` → `players`). Cualquier sección a dos toques, sin arrastrar. Al elegir una, la hoja se cierra; también con Escape (el foco vuelve a «Más») y al tocar fuera. La
  actual va marcada (`aria-current="page"`) en la barra, o en «Más» si no está en ella. Los avisos y contadores de cada sección se ven también ahí. Nada queda tapado por la barra: el final de cada vista se puede leer.
- **M3. Dedos.** Todo lo que se pulsa mide al menos 40 × 40 px, o 24 × 24 si es un enlace dentro de un texto o una celda. Ningún texto por debajo de 12 px. Los campos de texto, a 16 px (si no, el iPhone hace zoom).
- **M4. Sin desbordar.** Ninguna sección se sale a lo ancho, ni con nombres largos.
- **M5. Mapa con el dedo.** Arrastrar mueve el mapa también si el dedo empieza encima de un marcador; un toque corto sobre él lo abre. Dos dedos acercan y alejan alrededor del punto medio, y si se levanta uno se sigue
  moviendo sin saltos. Tras un gesto interrumpido (`pointercancel`), el siguiente funciona. Botones de acercar y alejar de 44 px.
- **M6. Mapa grande.** Ocupa al menos el 60 % del alto de la pantalla y deja un margen por el que se puede desplazar la página.
- **M8. El mapa va suave.** Hoy, con un procesador cinco veces más lento (un móvil corriente), cada imagen al arrastrar tarda 67 ms con 145 marcadores y 201 ms con 680, porque en cada una se recolocan todos los
  marcadores uno a uno. Con 300 marcadores y esa lentitud, la mediana tiene que bajar de 35 ms. Un refresco de datos con el mapa abierto no puede bloquear la página más de 100 ms seguidos (hoy, hasta 341 ms), y no
  repinta lo que no está a la vista.
- **M7. En escritorio nada se mueve sin querer:** a 1440 px ni la barra de abajo ni la hoja existen a la vista, y cada pieza está y mide lo que dice
  `escritorio.json`. Si el cambio es a propósito, se vuelve a grabar: `node tests/navegador/movil.cjs M7 --actualiza`.

## 5. Ronda de mejoras (P1 a P18, `ronda.cjs`)

Lo de las partes 1 a 4 sigue valiendo.

- **P1. Un servidor colgado no frena a otro.** Si una lectura no contesta y se cambia de servidor o se pulsa «Actualizar», se cancela y la nueva sale al momento (menos de 2 s; hoy, hasta 20). Lo que llegue tarde de la anterior no pisa nada.
- **P2. El mapa colgado no frena el resto.** Con `/map` sin contestar, `/state` se sigue pidiendo en cada ciclo, con el mapa abierto o en otra sección, y «Actualizar» no se queda ocupado. Nunca dos `/map` a la vez: pasados 10 s sin contestar, el nuevo cancela al anterior (antes se le deja acabar: con mala cobertura tarda más que la foto siguiente), y salir del mapa también lo cancela. Todo esto, también en navegadores sin `AbortSignal.any` (`viejos.cjs`).
- **P3. Sin etiquetas pegadas.** Al cerrar con el dedo una ficha abierta desde el mapa, `#map-tip` no se ve. Con el teclado sobre un marcador, sí.
- **P4. Un solo número de conectados.** La ficha del grupo usa el mismo criterio que la tabla y que las insignias de sus miembros (`onlineListKnown()`), también con la fuente `slplayers` y RCon caído.
- **P5. Grupos que dejan de existir para el servidor.** Con `health.groups.status` en `absent`, la ficha de grupo abierta se cierra. Nunca dice «Grupo disuelto» por eso.
- **P6. Del grupo al mapa.** Con `map.view`, la ficha del grupo y la alerta `group_online_limit` tienen un botón «Ver en el mapa» con `data-map-group="<id>"`. Cierra los diálogos y abre Mapa con el lateral en Jugadores, `#map-player-query` con el nombre del
  grupo y el mapa encuadrado en sus miembros (si ninguno tiene posición, en la bandera). Ese buscador encuentra también por nombre de grupo y lo dice en su texto de ayuda. Sin `map.view` no hay botón.
- **P7. Ficha del grupo al grano.** Los miembros conectados van primero y el líder encabeza su bloque. No salen datos vacíos («—») ni «Alta: 0 s desde el arranque»; el identificador interno, al final. Si una ficha se abre desde otra, `#detail-back` dice «Volver a <nombre>»
  y vuelve a la anterior, sin salir del diálogo ni perder el foco; en la primera no se ve.
- **P8. Mapa y pulgar.** Un toque abre el marcador cuyo centro esté más cerca del dedo, hasta 22 px, y no el que quede encima. Más lejos, el que haya debajo del dedo; en terreno vacío, nada. A 640 × 360 los botones de zoom se ven enteros sobre la barra, sin bajar.
- **P9. Grupos en el móvil e historial.** El nombre del líder lleva «Líder». Cada historial (el general y el de la ficha) tiene un `<select class="group-kind">` con `""` Todos, `members` Miembros (`joined`, `left`, `leader`) y `flag` Bandera (`created`, `dissolved`, `tier`,
  `flag_raised`, `flag_lowered`). Si no hay coincidencias y quedan páginas, dice que solo ha buscado en lo cargado y que «Ver más cambios» busca más atrás.
- **P10.** «Al iniciar el registro había al menos N grupos» mientras queden páginas por cargar; «había N», con todo cargado.
- **P11. Cambio de líder.** Sin líder previo no dice «en lugar de». Si el grupo se queda sin líder, lo dice y nombra al anterior.
- **P12.** El contador de Grupos dice «5» sin buscar y «1 de 5» buscando.
- **P13.** Sin posición en vivo, la ficha del jugador dice siempre «Posición del último evento».
- **P14.** Ningún texto fijo dice cada cuánto se actualiza la página si no es verdad.
- **P15.** A 360 px, el Steam64 cabe en una línea y el botón de estado del servidor parece un botón (borde y flecha).
- **P16. Tableta (701 a 850 px) y móvil tumbado.** Las tarjetas de una misma fila empiezan a la misma altura. El desplegable de servidor no ocupa más de lo que necesita su texto, con un tope razonable.
- **P17.** Ningún texto por debajo de 12 px en el móvil, tampoco la N de la brújula.
- **P18.** Los títulos no saltan de nivel. Las coordenadas van siempre en el orden X, Z, altura. Al cambiar de sección con el ratón o el dedo no queda un recuadro alrededor del título.

## 6. El modo historia, segunda vuelta (P19 a P31, `ronda-historia.cjs`)

La parte 3 sigue valiendo, salvo la casilla de H6, que cambia en P26.

- **P19. El recorrido no inventa caminos.** Además de en los huecos de H5, la línea se corta entre el último punto antes de una muerte del jugador (`category: "death"`, `role: "self"`) y el primero de después, y entre dos puntos seguidos que pidan
  ir a más de 100 m/s (reaparece, o un administrador lo mueve). Mientras tanto el cursor se queda en la última posición conocida, como en un hueco.
- **P20. La ficha siempre se ve.** Con `#player-menu` abierto, abrir cualquier ficha (una bandera con el teclado, un resultado de la búsqueda) cierra el menú y enseña la ficha entera.
- **P21. Sesiones al día.** Cada respuesta de la ruta repinta `#history-sessions`, y sigue elegida la misma sesión (la de igual `start`) aunque haya cambiado de sitio. En modo historia, «Actualizar» (`#refresh`) vuelve a pedir lo que se está viendo: mientras
  llega se sigue viendo lo anterior, y al llegar no se mueven la cámara, el cursor de tiempo ni el evento elegido. Si falla, queda lo anterior y se avisa en `#history-status`.
- **P22. La historia no depende de `/map`.** Si `/map` falla, antes o durante, se ven el recorrido, las marcas y el cursor, y se puede mover y acercar: el tamaño del mundo también viene en `world_size` de `GET /api/servers`. El terreno que ya se veía no se borra
  mientras se sigue en el modo historia.
- **P23. Encuadre.** Al abrir una sesión caben en el mapa el recorrido y todos sus eventos importantes con posición. Al elegir un evento, el mapa lo centra y no se acerca más de 4 aumentos (`400 %`); si ya estaba más cerca, se queda como estaba.
- **P24. Se lee en claro y en oscuro.** En «Todas», los tramos de fondo tienen al menos 2:1 de contraste con el mapa y el tramo elegido 3:1, en los dos temas. Al elegir un evento o mover el tiempo, lo ya andado se ve más fuerte que lo que queda por andar;
  recién abierta la sesión, todo igual.
- **P25. Moverse por el tiempo.** Junto a `#history-moment`, `#history-prev` («Evento anterior») y `#history-next` («Evento siguiente») eligen el evento de antes o de después en la lista, con el filtro puesto y desde donde esté el cursor, sin saltarse los que
  coinciden en hora. Recién abierta la sesión, «siguiente» elige el primero. Si no hay más en ese sentido, `disabled`. En `#history-time`, una flecha del teclado son 30 s con una sesión y 5 min con «Todas». En un hueco, `#history-position` dice «Última conocida
  hace <cuánto>» y sus coordenadas, y `#history-cursor` lleva la clase `is-gap` y se ve distinto.
- **P26. Filtro.** `<select id="history-filter">` sustituye a la casilla `#history-important`: `important` «Importantes» (de entrada), `combat` «Combate» (muertes, bajas, golpes e inconsciencias) y `all` «Todos». Vale para la lista y para las marcas del mapa, que
  siguen siendo solo de eventos importantes. La lista va de 100 en 100 y, si hay más de una página, dice «1 a 100 de 412».
- **P27. Marcas en el mismo sitio.** Es lo normal al morir: inconsciente, muerte y desconexión en el mismo punto. Se puede elegir cada una desde el mapa: o se separan, o se juntan en una con su número (`data-cluster`) y cada pulsación elige la siguiente. El número
  no se despega de su icono al elegirla. Una marca con una muerte dentro enseña la muerte, y la primera pulsación la elige.
- **P28. Teclado y lector de pantalla.** La etiqueta de cada marca lleva la hora y el texto. El `aria-valuetext` de `#history-time` dice la hora y dónde estaba (o que es la última posición conocida). `Inicio` (`Home`) sobre `#map-stage` encuadra el recorrido, como
  `#fit-map`. El nombre accesible de `#map-history` es «Historia de <nombre>», el de «Todas» incluye cuántas son, y «≈» se lee como hora aproximada.
- **P29. Pantallas bajas.** A 640 × 360 y a 720 × 450 (un portátil con el zoom al 200 %), al abrir la historia se ven a la vez y enteros el mapa y `#history-clock`, por encima de la barra. En el móvil, los botones del mapa no tapan los números del borde.
- **P30. Atajos.** Al localizar en el mapa a un jugador, o un evento suyo con Steam64, `#event-context` lleva un botón `[data-player-action="history"]` «Ver historia», también para quien no puede abrir fichas. `#history-selection` lleva `#history-copy` «Copiar»: una
  línea con fecha y hora local, jugador, texto y coordenadas («22/12/2026 09:41:00 · Ana · mató al jugador "Eva" · X 4460 · Z 8190»), sin coordenadas si el evento no las trae.
- **P31. Textos.** `#detail-kind` con el menú abierto: «Jugador en el mapa». Las horas de `#history-sessions`, sin segundos. `#history-key` explica «≈ hora aproximada». En modo historia `#fit-map` dice «Encuadrar recorrido»; al salir, lo de siempre. Con `truncated`:
  «Hay demasiados eventos: faltan los más antiguos, empezando por los que no son importantes.»; y solo en «Todas», además: «Elige una sesión para verla entera.»
- **P25b. Al abrir una sesión sale dónde apareció.** La primera muestra llega unos segundos después de conectarse: si llega en los 30 s siguientes, vale como
  posición de partida. Nada de «Sin posición» al abrir una sesión con recorrido, ni la última posición de la sesión anterior.

## 7. Logo (`logo.cjs`)

- **L1:** en escritorio y en un móvil ancho apaisado, el logo no parece un enlace: sin subrayar y con el color de la barra lateral.
- **L2:** se encuentra por su nombre, es la segunda parada del tabulador, enseña su recuadro y al pulsarlo abre el inicio.
- **L3:** hasta 850 px no se ve.
