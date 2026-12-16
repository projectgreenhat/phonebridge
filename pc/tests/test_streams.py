import socket
import struct
import threading

from phonebridge import streams


def test_open_stream_sends_token():
    srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
    port = srv.getsockname()[1]
    got = {}

    def accept():
        c, _ = srv.accept()
        got["data"] = streams.recv_exact(c, 4 + 2 + 32)
        c.close()

    t = threading.Thread(target=accept); t.start()
    s = streams.open_stream(port, "a" * 32); t.join(2); s.close(); srv.close()
    assert got["data"][:4] == b"PBTK"
    assert struct.unpack(">H", got["data"][4:6])[0] == 32
    assert got["data"][6:] == b"a" * 32
