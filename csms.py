"""
A minimal OCPP 1.6J Central System (CSMS).

Chargers connect to this server as WebSocket clients using the "ocpp1.6"
subprotocol. The CSMS handles the OCPP Core profile and keeps a registry of
connected chargers so you can also send commands back to them.

Run locally:   python csms.py
On Heroku:     the Procfile runs this file; it binds to $PORT automatically.
"""

import asyncio
import logging
import os
from datetime import datetime, timezone

import websockets
from websockets.asyncio.server import serve

from ocpp.routing import on
from ocpp.v16 import ChargePoint as BaseChargePoint
from ocpp.v16 import call_result
from ocpp.v16.enums import (
    Action,
    AuthorizationStatus,
    DataTransferStatus,
    RegistrationStatus,
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("csms")

# How often (seconds) the CSMS tells chargers to send a Heartbeat.
HEARTBEAT_INTERVAL = int(os.environ.get("HEARTBEAT_INTERVAL", "300"))

# Registry of currently connected chargers: charge_point_id -> ChargePoint
CONNECTED = {}

# A trivial running transaction counter. In production this must come from a
# database (see the README note on Heroku's ephemeral filesystem).
_next_transaction_id = 1


def _now():
    return datetime.now(tz=timezone.utc).isoformat()


def _accepted_tag():
    """Standard 'this RFID/id token is authorised' response body."""
    return {"status": AuthorizationStatus.accepted}


class ChargePoint(BaseChargePoint):
    """Server-side handler for a single connected charger.

    Each method decorated with @on(...) responds to a message the charger
    sends to us. Returning a call_result.* object sends the reply.
    """

    @on(Action.boot_notification)
    async def on_boot_notification(
        self, charge_point_vendor, charge_point_model, **kwargs
    ):
        log.info("BootNotification from %s (%s / %s)",
                 self.id, charge_point_vendor, charge_point_model)
        return call_result.BootNotification(
            current_time=_now(),
            interval=HEARTBEAT_INTERVAL,
            status=RegistrationStatus.accepted,
        )

    @on(Action.heartbeat)
    async def on_heartbeat(self, **kwargs):
        return call_result.Heartbeat(current_time=_now())

    @on(Action.status_notification)
    async def on_status_notification(
        self, connector_id, error_code, status, **kwargs
    ):
        log.info("Status from %s connector %s: %s (%s)",
                 self.id, connector_id, status, error_code)
        return call_result.StatusNotification()

    @on(Action.authorize)
    async def on_authorize(self, id_tag, **kwargs):
        # Accept every tag. Replace with a real allow-list / DB lookup.
        log.info("Authorize %s on %s", id_tag, self.id)
        return call_result.Authorize(id_tag_info=_accepted_tag())

    @on(Action.start_transaction)
    async def on_start_transaction(
        self, connector_id, id_tag, meter_start, timestamp, **kwargs
    ):
        global _next_transaction_id
        tx = _next_transaction_id
        _next_transaction_id += 1
        log.info("StartTransaction on %s connector %s tag %s -> tx %s",
                 self.id, connector_id, id_tag, tx)
        return call_result.StartTransaction(
            transaction_id=tx,
            id_tag_info=_accepted_tag(),
        )

    @on(Action.stop_transaction)
    async def on_stop_transaction(
        self, meter_stop, timestamp, transaction_id, **kwargs
    ):
        log.info("StopTransaction tx %s on %s, meter_stop=%s",
                 transaction_id, self.id, meter_stop)
        return call_result.StopTransaction(id_tag_info=_accepted_tag())

    @on(Action.meter_values)
    async def on_meter_values(self, connector_id, meter_value, **kwargs):
        log.info("MeterValues from %s connector %s: %s samples",
                 self.id, connector_id, len(meter_value))
        return call_result.MeterValues()

    @on(Action.data_transfer)
    async def on_data_transfer(self, vendor_id, **kwargs):
        log.info("DataTransfer from %s vendor %s", self.id, vendor_id)
        return call_result.DataTransfer(status=DataTransferStatus.accepted)


async def on_connect(websocket):
    """Called once per charger connection."""
    # The charger puts its identity in the URL path, e.g. ws://host/CP_1
    charge_point_id = websocket.request.path.strip("/") or "unknown"

    # Require the OCPP 1.6 subprotocol; refuse anything else.
    try:
        requested = websocket.request.headers["Sec-WebSocket-Protocol"]
    except KeyError:
        log.warning("%s connected without a subprotocol; closing", charge_point_id)
        return await websocket.close(code=1002)

    if not websocket.subprotocol:
        log.warning("%s requested %s, no match for 'ocpp1.6'; closing",
                    charge_point_id, requested)
        return await websocket.close(code=1002)

    cp = ChargePoint(charge_point_id, websocket)
    CONNECTED[charge_point_id] = cp
    log.info("Charger connected: %s (%d online)", charge_point_id, len(CONNECTED))

    try:
        await cp.start()
    except websockets.ConnectionClosed:
        pass
    finally:
        CONNECTED.pop(charge_point_id, None)
        log.info("Charger disconnected: %s (%d online)",
                 charge_point_id, len(CONNECTED))


async def health_check(connection, request):
    """Answer plain HTTP probes (browser / uptime monitor) with 200.

    Returning None lets the request fall through to the WebSocket handshake,
    which is what the chargers need.
    """
    import http

    if request.path in ("/", "/health", "/healthz"):
        return connection.respond(http.HTTPStatus.OK, "OCPP 1.6 CSMS running\n")
    return None


async def main():
    port = int(os.environ.get("PORT", "9000"))
    async with serve(
        on_connect,
        "0.0.0.0",
        port,
        subprotocols=["ocpp1.6"],
        process_request=health_check,
        # Heroku closes idle connections after ~55s; pings keep them alive.
        ping_interval=20,
        ping_timeout=20,
    ):
        log.info("CSMS listening on 0.0.0.0:%s", port)
        await asyncio.get_running_loop().create_future()  # run forever


if __name__ == "__main__":
    asyncio.run(main())
