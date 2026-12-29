"""A client that breaks off in the middle of its request body leaves nothing in the log of the real server."""
import socket

from testkit.fakes.e2e import CONTEXT

REQUEST_ID = "cut-off-request"


def send_part_of_a_body(server, token):
    """Announce a body of 1000 bytes, send a few of them and break off; returns once the server has hung up too."""
    head = (f"POST {CONTEXT}/api/v1/workflow/decide HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {token}\r\n"
            f"X-Request-ID: {REQUEST_ID}\r\nContent-Type: application/json\r\nContent-Length: 1000\r\n\r\n")
    with socket.create_connection(("127.0.0.1", server.port), timeout=5) as connection:
        connection.sendall(head.encode() + b'{"doc_id": "cut')
        connection.shutdown(socket.SHUT_WR)
        while connection.recv(4096):
            pass


def test_a_request_cut_off_in_its_body_leaves_nothing_in_the_server_log(admin_user, e2e_server):
    client = e2e_server.start().client()
    client.login(admin_user)

    send_part_of_a_body(e2e_server, client.token)
    # Answered after the server has dealt with the request that was cut off.
    assert client.get("/api/v1/projects").status_code == 200

    log = e2e_server.log_path.read_text(encoding="utf-8", errors="replace")
    assert "client disconnected before the request body was read" not in log and REQUEST_ID not in log
    assert "Exception in ASGI application" not in log and "ClientDisconnect" not in log
