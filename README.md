# OCPP 1.6J CSMS

A minimal Central System (CSMS) for OCPP 1.6J, built on
[mobilityhouse/ocpp](https://github.com/mobilityhouse/ocpp) and
[websockets](https://websockets.readthedocs.io/). Chargers connect as
WebSocket clients using the `ocpp1.6` subprotocol; this server handles the
OCPP Core profile and tracks connected chargers.

## Files

- `csms.py` (the server)
- `requirements.txt` (pinned dependencies)
- `Procfile` (tells Heroku how to start the app)
- `.python-version` (Python runtime for Heroku)

## Run locally

```bash
pip install -r requirements.txt
python csms.py
```

It listens on `ws://localhost:9000`. Point a charger (or simulator) at
`ws://localhost:9000/<CHARGER_ID>`, e.g. `ws://localhost:9000/CP_1`, with the
`ocpp1.6` subprotocol. The path segment after the host is used as the charger's
identity. Hitting `http://localhost:9000/health` in a browser returns 200.

## Deploy to Heroku

```bash
heroku login
heroku create your-csms-name
git init && git add . && git commit -m "OCPP 1.6 CSMS"
git push heroku main          # or 'master', matching your branch
heroku ps:scale web=1
heroku logs --tail
```

Your chargers then connect to `wss://your-csms-name.herokuapp.com/<CHARGER_ID>`
(note `wss://`, the TLS WebSocket scheme; Heroku terminates TLS for you). The
app binds to Heroku's `$PORT` automatically, so no extra config is needed.

### Heroku caveats worth knowing

- **State is not persistent.** The `CONNECTED` registry and transaction
  counter live in memory. Dynos restart at least daily and the filesystem is
  ephemeral, so anything you need to keep (transactions, meter readings, auth
  lists) belongs in a database. Add Heroku Postgres
  (`heroku addons:create heroku-postgresql:essential-0`) and write to it from
  the handlers.
- **One dyno, or shared state.** A WebSocket lives on one specific dyno. If you
  scale to 2+ web dynos, a charger is connected to only one of them, so you
  cannot reach every charger from any dyno without a shared backplane
  (e.g. Redis pub/sub). Start with `web=1`.
- **Idle timeout.** Heroku drops connections idle for ~55s. The server sets
  WebSocket `ping_interval=20`, which keeps connections alive under that limit.
- **Reconnects.** When a dyno restarts, all chargers drop and must reconnect.
  Most chargers reconnect on their own; confirm yours does.

## Extending it

The `@on(...)` methods in `csms.py` handle messages the charger sends to you.
To send a command *to* a charger (CSMS-initiated), look it up in `CONNECTED`
and call it. Sketch:

```python
from ocpp.v16 import call
from ocpp.v16.enums import ChargePointStatus

async def remote_start(charge_point_id, id_tag):
    cp = CONNECTED.get(charge_point_id)
    if cp is None:
        return None
    return await cp.call(call.RemoteStartTransaction(id_tag=id_tag))
```

Other common CSMS-initiated calls: `RemoteStopTransaction`, `Reset`,
`ChangeConfiguration`, `GetConfiguration`, `TriggerMessage`,
`ChangeAvailability`. Right now there is no external way to trigger these; to
drive them you would add a small control surface (an HTTP route or admin
WebSocket) that calls functions like the one above.
