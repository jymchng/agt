"""Wasmer Edge entry point."""

import os

import certifi

from agt.session_api.server import serve

if __name__ == "__main__":
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    serve()
