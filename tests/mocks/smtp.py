"""A tiny SMTP sink for the e-mail notifier (docs/design/04-testing.md section 8.9).

``with serve_smtp(require_auth=("user", "pass"), fail={"RCPT": 550}) as (host, port, received):``
listens on ``127.0.0.1:0`` in a thread (stdlib ``socketserver``) and speaks EHLO/HELO,
AUTH PLAIN/LOGIN, MAIL, RCPT, DATA, RSET, NOOP and QUIT without TLS. ``received`` collects the
delivered ``email.message.EmailMessage``s; ``fail`` answers a command with the given code;
``host="::1"`` listens on IPv6 loopback instead.
"""

from __future__ import annotations

import base64
import socket
import socketserver
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from email import message_from_bytes, policy
from email.message import EmailMessage
from typing import cast


@contextmanager
def serve_smtp(
    *,
    require_auth: tuple[str, str] | None = None,
    fail: dict[str, int] | None = None,
    host: str = "127.0.0.1",
) -> Iterator[tuple[str, int, list[EmailMessage]]]:
    received: list[EmailMessage] = []
    failures = {k.upper(): v for k, v in (fail or {}).items()}

    class Handler(socketserver.StreamRequestHandler):
        def reply(self, line: str) -> None:
            self.wfile.write(line.encode() + b"\r\n")

        def read(self) -> str:
            return self.rfile.readline().decode(errors="replace").rstrip("\r\n")

        def check_auth(self, user: str, password: str) -> None:
            self.authed = require_auth is not None and (user, password) == require_auth
            self.reply("235 2.7.0 Authentication successful" if self.authed else "535 5.7.8 Bad")

        def handle(self) -> None:
            self.authed = False
            self.reply("220 mock ESMTP")
            while line := self.read():
                verb = line.split(" ", 1)[0].upper()
                argument = line[len(verb) :].strip()
                if verb in failures:
                    self.reply(f"{failures[verb]} injected failure")
                elif verb == "EHLO":
                    self.reply("250-mock")
                    self.reply("250 AUTH PLAIN LOGIN")
                elif verb in ("HELO", "RSET", "NOOP"):
                    self.reply("250 OK")
                elif verb == "AUTH":
                    mechanism, _, initial = argument.partition(" ")
                    if mechanism.upper() == "PLAIN":
                        if not initial:
                            self.reply("334 ")
                            initial = self.read()
                        _, user, password = base64.b64decode(initial).decode().split("\0")
                    else:  # LOGIN, with or without the user name as initial response
                        if not initial:
                            self.reply("334 VXNlcm5hbWU6")
                            initial = self.read()
                        user = base64.b64decode(initial).decode()
                        self.reply("334 UGFzc3dvcmQ6")
                        password = base64.b64decode(self.read()).decode()
                    self.check_auth(user, password)
                elif verb == "MAIL":
                    ok = require_auth is None or self.authed
                    self.reply("250 OK" if ok else "530 5.7.0 Authentication required")
                elif verb == "RCPT":
                    self.reply("250 OK")
                elif verb == "DATA":
                    self.reply("354 End data with <CR><LF>.<CR><LF>")
                    lines: list[bytes] = []
                    while (raw := self.rfile.readline()) not in (b".\r\n", b".\n", b""):
                        lines.append(raw[1:] if raw.startswith(b"..") else raw)
                    mail = message_from_bytes(b"".join(lines), policy=policy.default)
                    received.append(cast(EmailMessage, mail))
                    self.reply("250 OK queued")
                elif verb == "QUIT":
                    self.reply("221 Bye")
                    return
                else:
                    self.reply("502 Command not implemented")

    class Server(socketserver.ThreadingTCPServer):
        address_family = socket.AF_INET6 if ":" in host else socket.AF_INET

    server = Server((host, 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="smtp-sink", daemon=True)
    thread.start()
    try:
        yield host, server.server_address[1], received
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
