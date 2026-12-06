"""
No test may reach the real internet. On a machine with a slow or hijacked DNS, an unmocked request would hang for
minutes instead of failing, hiding which test is at fault. Any attempt to open a real connection now fails at once,
and the error names the address, so the test that forgot to mock it shows up immediately.
"""
import socket

_real_connect = socket.socket.connect
_real_getaddrinfo = socket.getaddrinfo
LOCAL = {"localhost", "127.0.0.1", "::1", "testserver", ""}


def _blocked(host, *a, **k):
    # Fails like a machine with no internet (the code under test already copes with that), and instantly.
    raise socket.gaierror(socket.EAI_NONAME, f"tests must not use the network (tried to reach {host!r}); mock the request")


def _guard_connect(self, address, *args, **kwargs):
    host = address[0] if isinstance(address, tuple) else address
    if str(host) not in LOCAL and not str(host).startswith("/"):
        _blocked(host)
    return _real_connect(self, address, *args, **kwargs)


def _guard_getaddrinfo(host, *args, **kwargs):
    if host is not None and str(host) not in LOCAL:
        _blocked(host)
    return _real_getaddrinfo(host, *args, **kwargs)


socket.socket.connect = _guard_connect
socket.getaddrinfo = _guard_getaddrinfo
