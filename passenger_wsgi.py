"""Entry point cPanel (Setup Python App / Passenger di LiteSpeed): bungkus app ASGI jadi WSGI.

ASGIMiddleware menyalakan thread event loop di __init__. LiteSpeed memuat file ini
sekali lalu fork proses anak; thread tidak ikut ter-fork, sehingga request menggantung
(-> 500 timeout). Karena itu middleware dibuat per proses, saat request pertama.
"""
import os

from a2wsgi import ASGIMiddleware

from app.main import app

_inner = None
_pid = None


def application(environ, start_response):
    global _inner, _pid
    if _pid != os.getpid():
        _inner, _pid = ASGIMiddleware(app), os.getpid()
    return _inner(environ, start_response)
