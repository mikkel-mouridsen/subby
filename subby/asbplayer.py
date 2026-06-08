"""Built-in asbplayer WebSocket server.

asbplayer is a WebSocket *client*: with its WebSocket client enabled it connects
out to a server at `ws://127.0.0.1:8766/ws` and waits for commands. Rather than
make the user run asbplayer's separate Go server, Subby hosts that endpoint
itself, on the GLib main loop the app already runs.

When asbplayer connects, "Send to asbplayer" pushes a `load-subtitles` command
straight down the socket; asbplayer loads it onto whatever video it's attached
to. We also answer asbplayer's application-level "PING" keepalive with "PONG".

Protocol reference (and the Go server this replaces):
https://killergerbah.github.io/asbplayer/docs/reference/external-api
"""

from __future__ import annotations

import base64
import json
import uuid
from pathlib import Path

import gi

gi.require_version("Soup", "3.0")
from gi.repository import GLib, Soup  # noqa: E402

DEFAULT_PORT = 8766
_WS_PATH = "/ws"


class AsbPlayerError(RuntimeError):
    pass


class AsbPlayerServer:
    """A loopback WebSocket server that asbplayer connects to. Construct once,
    `start()` it, and keep it for the app's lifetime."""

    # How many consecutive ports to try if the preferred one is busy.
    _PORT_SCAN = 10

    def __init__(self, port: int = DEFAULT_PORT) -> None:
        self.preferred_port = port or DEFAULT_PORT
        self.port = self.preferred_port
        self._server: Soup.Server | None = None
        self._clients: set[Soup.WebsocketConnection] = set()

    # -- lifecycle -----------------------------------------------------
    @property
    def is_running(self) -> bool:
        return self._server is not None

    @property
    def client_count(self) -> int:
        # Drop any connections that have since closed.
        self._clients = {
            c for c in self._clients if c.get_state() == Soup.WebsocketState.OPEN
        }
        return len(self._clients)

    @property
    def ws_url(self) -> str:
        return f"ws://127.0.0.1:{self.port}{_WS_PATH}"

    def start(self) -> None:
        """Bind the server. Idempotent. Tries the preferred port first, then a
        small range above it so a stale instance or asbplayer's own Go server
        holding the port doesn't stop Subby from starting. `self.port` is updated
        to the port actually bound. Raises AsbPlayerError only if the whole range
        is unavailable.

        Returns whether a non-preferred (fallback) port had to be used, so the
        caller can tell the user to repoint asbplayer.
        """
        if self._server is not None:
            return False
        server = Soup.Server()
        server.add_websocket_handler(_WS_PATH, None, None, self._on_connect, None)

        last_err = ""
        for candidate in range(
            self.preferred_port, self.preferred_port + self._PORT_SCAN
        ):
            try:
                ok = server.listen_local(candidate, Soup.ServerListenOptions.IPV4_ONLY)
            except GLib.Error as exc:
                last_err = exc.message
                continue
            if ok:
                self.port = candidate
                self._server = server
                return candidate != self.preferred_port

        tail = f" ({last_err})" if last_err else ""
        raise AsbPlayerError(
            f"Couldn't start the asbplayer server on ports "
            f"{self.preferred_port}–{self.preferred_port + self._PORT_SCAN - 1}{tail}. "
            "Another program may be using them."
        )

    def stop(self) -> None:
        if self._server is not None:
            self._server.disconnect()
            self._server = None
        self._clients.clear()

    # -- connection handling -------------------------------------------
    def _on_connect(
        self,
        _server: Soup.Server,
        _msg: Soup.ServerMessage,
        _path: str,
        conn: Soup.WebsocketConnection,
        _user_data,
    ) -> None:
        self._clients.add(conn)
        conn.connect("message", self._on_message)
        conn.connect("closed", lambda c: self._clients.discard(c))
        conn.connect("error", lambda c, _e: self._clients.discard(c))

    def _on_message(
        self,
        conn: Soup.WebsocketConnection,
        _data_type: int,
        message: GLib.Bytes,
    ) -> None:
        # asbplayer sends a literal "PING" keepalive expecting "PONG"; everything
        # else is a command response we don't need to correlate.
        data = message.get_data() or b""
        if data.strip() == b"PING":
            conn.send_text("PONG")

    # -- sending -------------------------------------------------------
    def send_subtitle(self, srt_path: Path) -> None:
        """Push a subtitle file to every connected asbplayer. Must be called on
        the GLib main thread. Raises AsbPlayerError if nothing is connected or
        the file can't be read."""
        if not self.is_running:
            raise AsbPlayerError("The asbplayer server isn't running.")

        srt_path = Path(srt_path)
        if not srt_path.exists():
            raise AsbPlayerError(f"subtitle file not found: {srt_path}")

        clients = [
            c for c in self._clients if c.get_state() == Soup.WebsocketState.OPEN
        ]
        if not clients:
            raise AsbPlayerError(
                "asbplayer isn't connected. In asbplayer's settings, enable the "
                f"WebSocket client and point it at {self.ws_url}, then open a "
                "video and try again."
            )

        try:
            data = srt_path.read_bytes()
        except OSError as exc:
            raise AsbPlayerError(f"couldn't read {srt_path.name}: {exc}") from exc

        command = json.dumps(
            {
                "command": "load-subtitles",
                "messageId": uuid.uuid4().hex,
                "body": {
                    "files": [
                        {
                            "name": srt_path.name,
                            "base64": base64.b64encode(data).decode("ascii"),
                        }
                    ]
                },
            }
        )
        sent = 0
        for conn in clients:
            try:
                conn.send_text(command)
                sent += 1
            except GLib.Error:
                self._clients.discard(conn)
        if sent == 0:
            raise AsbPlayerError("asbplayer disconnected before the subtitle was sent.")
