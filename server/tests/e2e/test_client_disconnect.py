"""A client that breaks off in the middle of its request body leaves no traceback in the log of the real server."""
import socket

from testkit import wait
from testkit.fakes.e2e import CONTEXT

REQUEST_ID = "cut-off-request"


def send_part_of_a_body(server, token):
    """Announce a body of 1000 bytes, send a few of them and close the connection."""
    head = (f"POST {CONTEXT}/api/v1/workflow/decide HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {token}\r\n"
            f"X-Request-ID: {REQUEST_ID}\r\nContent-Type: application/json\r\nContent-Length: 1000\r\n\r\n")
    with socket.create_connection(("127.0.0.1", server.port), timeout=5) as connection:
        connection.sendall(head.encode() + b'{"doc_id": "cut')


def test_a_request_cut_off_in_its_body_is_one_line_in_the_server_log(admin_user, e2e_server):
    client = e2e_server.start().client()
    client.login(admin_user)

    def log():
        return e2e_server.log_path.read_text(encoding="utf-8", errors="replace")

    send_part_of_a_body(e2e_server, client.token)
    wait.until(lambda: REQUEST_ID in log() or "Exception in ASGI application" in log(), timeout=15,
               message="the server logged nothing about the request that was cut off")

    assert "client disconnected before the request body was read" in log()
    assert "Exception in ASGI application" not in log() and "ClientDisconnect" not in log()
    assert client.get("/api/v1/projects").status_code == 200
