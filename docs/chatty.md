# Chatty: chat y presencia de Twitch en el central

Chatty captura el **chat** y la **lista de cuentas con el chat conectado** de los
canales de Twitch que se le indiquen, la guarda 30 días en la base del central y
la cruza con los jugadores de los servidores para avisar de un posible *stream
sniping*. También da a NexoBot seis herramientas de solo lectura para consultar
y cruzar esos datos.

Antes de activarlo:

- **No es «quién ve el directo».** Lo máximo que da Twitch es la lista de
  cuentas **logueadas con el chat conectado**. Quien mira sin iniciar sesión, con
  el chat cerrado o con otra cuenta no aparece. Por eso la interfaz, la API y
  NexoBot dicen siempre «presentes en el chat (aprox.)» y devuelven
  `approximate: true`.
- **Una coincidencia de nick es un indicio, no una prueba.** La incidencia es de
  severidad `warning` y no ejecuta nada: la revisa un administrador.
- **Términos de Twitch.** Conservar los registros del chat y cruzar identidades
  encaja en la cláusula del Developer Agreement sobre no recopilar información
  de usuarios de Twitch. Antes de activarlo en producción, lee el texto vigente
  (legal.twitch.com) y decide con tu abogado. La mitigación que trae el panel es
  operativa: solo canales de streamers que lo piden, retención de 30 días, nada
  público, permisos propios y auditoría de las descargas.

## 1. Registrar la app pública de Twitch

1. Entra en <https://dev.twitch.tv/console/apps> con la cuenta del panel y crea
   una aplicación. Tipo: **pública** (cliente público, **sin** client secret).
2. Nombre y categoría libres; como *Redirect URL* vale cualquiera, por ejemplo
   `http://localhost:3000`, aunque Chatty no use redirecciones (usa el
   **Device Code Grant Flow**). Hay guías que indican que el registro la exige
   igualmente; no se ha podido comprobar con una app real.
3. Copia el **Client ID**. El Client Secret no hace falta y no se usa.
4. Los permisos (scopes) que pide Chatty son fijos:
   `moderator:read:chatters user:read:moderated_channels chat:read`.

## 2. Las dos variables de entorno

En la máquina del central (y **nunca** en `panel.toml`):

| Variable | Qué es |
|---|---|
| `SGPANEL_TWITCH_CLIENT_ID` | el Client ID de la app pública |
| `SGPANEL_CHATTY_KEY` | una clave **Fernet** (base64 urlsafe de 32 bytes) con la que se cifran los tokens en la base |

Para generar la clave Fernet:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Guárdala como un secreto más (gestor de secretos, unidad cifrada). Si se pierde,
los tokens guardados dejan de poder descifrarse: no podrá usar las cuentas y
habrá que volver a conectarlas. Si falta cualquiera de las dos variables, las
cuentas están desactivadas (`capabilities.accounts = false`) y Chatty funciona en
**IRC anónimo**; la interfaz dice qué variable falta, nunca su valor.

Ningún token, refresh token ni `device_code` sale en una respuesta HTTP, en la
auditoría, en los logs ni en una herramienta de NexoBot. En la base van cifrados.

## 3. Activar Chatty y conectar una cuenta

1. Añade a `panel.toml` (ya está comentada en `panel.example.toml`):

   ```toml
   [central.chatty]
   enabled = true
   retention_days = 30
   ```

2. Reinicia el central. Al arrancar deja un aviso en el log recordando revisar el
   Developer Agreement y la retención.
3. En **Cuentas de Twitch** (necesita `chatty.manage`), pulsa **Conectar cuenta
   de Twitch**: aparece un código y un enlace (`https://www.twitch.tv/activate`)
   que se abre en otra pestaña. Introduce el código con la cuenta de Twitch que
   hará de moderadora y acepta. La vista consulta el estado cada pocos segundos;
   al terminar, la cuenta aparece en la lista.
4. Los tokens se validan al arrancar y **cada hora** (requisito de Twitch). El
   refresh token se renueva en cada refresco y se guarda, cifrado, en la misma
   transacción. Si Twitch lo rechaza, la cuenta pasa a `invalid` y sus canales
   vuelven a IRC sin perder datos.

## 4. Pedir al streamer que haga moderadora a la cuenta

La lista **completa** de logueados en el chat (Get Chatters) solo la puede pedir
el *broadcaster* o un moderador del canal. Para un canal seguido:

1. Añade el canal (**Seguir canal**) y elige la cuenta en el selector. Chatty
   comprueba con Twitch si esa cuenta es el broadcaster o una moderadora.
2. Si no lo es, el alta falla con:
   `La cuenta <cuenta> no es moderadora de <canal>; pide al streamer que la haga
   moderadora o sigue el canal sin cuenta`.
3. Pide al streamer que haga moderadora a esa cuenta en su canal
   (`/mod <cuenta>` en su chat). Vuelve a intentarlo o cámbialo con **Cambiar
   cuenta** en la tarjeta del canal.
4. Cada 30 minutos se vuelve a comprobar: si deja de ser moderadora (o Get
   Chatters responde 403), el canal baja a modo IRC, se registra el evento
   `capture_degraded` con `reason=not_moderator` y la tarjeta lo indica.

## 5. Qué muestra cada modo

| Modo | Cuándo | Qué da | Qué no da |
|---|---|---|---|
| `helix` | hay una cuenta válida que es broadcaster o moderadora | la lista completa de cuentas logueadas con el chat conectado, paginada, con un retraso que Twitch no documenta | anónimos y quien tenga el chat cerrado |
| `irc` | sin cuenta válida para ese canal (sala ≤ 1000) | JOIN/PART en lotes y la lista 353 al entrar | igual que arriba, y con más retraso |
| `chat_only` | sala > 1000 (no llegan JOIN/PART ni 353) | solo quien escribe (y quien sale en un USERNOTICE) | los que solo miran |
| `down` | sin conexión al IRC | nada; se registra `capture_down` | — |

- La tarjeta del canal lleva la insignia del modo, si está en directo
  (sí/no/«?»), espectadores y presentes; la **cobertura** (presentes entre
  espectadores) solo existe en modo `helix`.
- La presencia en `irc` se abre con JOIN o con la lista 353 y se cierra con PART;
  tras una reconexión, las presencias que no se confirman se cierran a los
  10 minutos. En `helix` manda la lista del sondeo: quien falta en **dos**
  sondeos seguidos se da por ido.
- Un mensaje de cualquiera de los dos modos refresca su presencia; en
  `chat_only` la presencia caduca tras 30 minutos sin escribir.

## 6. Retención

- Eventos, presencias y coincidencias: **30 días** (`retention_days`). La purga
  corre una vez al día, por lotes de 10 000 filas, y no bloquea las lecturas.
- Histórico de nicks de los jugadores (`player_name_history`): **365 días**. Es
  dato del jugador del propio servidor, no de Twitch. Se llena desde el día del
  despliegue con lo que confirma Steam, lo que trae la foto de DayZ y lo que
  aprende CFTools; el pasado no se puede recuperar.
- Dejar de seguir un canal **no borra** sus datos: deja de capturarse y lo que
  había se queda hasta que le toque la retención.
- Las descargas CSV/JSONL se auditan (`chatty_download`) con los filtros y el
  número de filas, **sin el contenido**, y tienen tope (`download_max_rows`).

## 7. Lo que no se ha probado contra Twitch real

- Que la app pública no exija Redirect URL para el device flow.
- Que Get Streams acepte un token de usuario sin scopes (si no, `live` queda en
  `null` y no hay cobertura).
- Que los lurkers logueados salgan en Get Chatters/IRC y las cifras del retraso.
- Los detalles de los tags de USERNOTICE/CLEARCHAT y el límite real de joins.
- El texto vigente del Developer Agreement.
