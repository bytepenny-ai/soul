"""AES-256-GCM for every vault layer.

Sealed value: version (1 byte) | nonce (12) | ciphertext with tag. The "context" is associated data, so values
can't be swapped between rows.
"""

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VERSION = 1
KEY_BYTES = 32


class DecryptError(Exception):
    """Wrong key or context, or the value was changed."""


class Envelope:
    @staticmethod
    def new_key() -> bytes:
        return AESGCM.generate_key(bit_length=256)

    @staticmethod
    def seal(key: bytes, plaintext: bytes, context: str) -> bytes:
        nonce = os.urandom(12)
        return bytes([VERSION]) + nonce + AESGCM(bytes(key)).encrypt(nonce, plaintext, context.encode())

    @staticmethod
    def open(key: bytes, sealed: bytes, context: str) -> bytes:
        if len(sealed) < 1 + 12 + 16 or sealed[0] != VERSION:
            raise DecryptError("Unknown or damaged sealed value")
        try:
            return AESGCM(bytes(key)).decrypt(sealed[1:13], sealed[13:], context.encode())
        except InvalidTag as error:
            raise DecryptError("The value can't be opened with this key and context") from error
