"""An encrypted database file: the whole database sealed with AES-256-GCM under a key made from a passphrase.

SQLite has no encryption built in, so the database lives in memory while the program runs and is written out sealed.
Nothing readable is ever written to disk. File layout:

    "PAENC001" | scrypt n(log2) r p (3 bytes) | salt (16) | nonce (12) | ciphertext + 16-byte tag

Everything before the ciphertext is authenticated, so changing the header, the ciphertext or using the wrong passphrase
all fail the same way, before any of it is used. A fresh random nonce is used for every save. A save writes a new file and
renames it over the old one, so a crash leaves the old file whole.

Limits worth knowing: the passphrase is the only protection (lose it and the data is gone, there is no recovery); the whole
database is held in memory (fine for personal data, not for gigabytes); and while the program runs, the key and the plain
database are in its memory.
"""
import hashlib
import os
import secrets
import sqlite3
import tempfile
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from src.core.db import prepare

MAGIC = b"PAENC001"
PARAMS_LEN, SALT_LEN, NONCE_LEN = 3, 16, 12
PREFIX_LEN = len(MAGIC) + PARAMS_LEN + SALT_LEN
HEADER_LEN = PREFIX_LEN + NONCE_LEN
DEFAULT_N_LOG2, R, P = 15, 8, 1
MAX_N_LOG2, MAX_R, MAX_P = 20, 16, 4          # a hostile file must not be able to demand unbounded memory or time


class VaultError(Exception):
    """The encrypted file cannot be used."""


class WrongPassphrase(VaultError):
    """The passphrase does not open the file, or the file was changed or damaged (the two cannot be told apart)."""


def is_encrypted(path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def _derive(passphrase: str, salt: bytes, n_log2: int, r: int, p: int) -> bytes:
    # The passphrase is hashed to plain text first: the scrypt binding reads its input as a C string and would silently cut a
    # passphrase at its first NUL character, so "pw" and "pw\x00anything" would open the same file.
    material = hashlib.sha256(b"personal-analytics-vault-v1" + passphrase.encode("utf-8")).hexdigest().encode("ascii")
    return Scrypt(salt=salt, length=32, n=2 ** n_log2, r=r, p=p).derive(material)


class Vault:
    """Open (or create) an encrypted database. `vault.conn` is an ordinary connection; `save()` seals it to disk."""

    def __init__(self, path, passphrase: str, *, n_log2: int = DEFAULT_N_LOG2):
        if not passphrase:
            raise VaultError("an empty passphrase protects nothing")
        self.path = Path(path)
        self.conn: sqlite3.Connection | None = None
        if self.path.exists():
            self._open_existing(passphrase)
        else:
            if not (10 <= n_log2 <= MAX_N_LOG2):
                raise VaultError("unsupported key-stretching setting")
            self._prefix = MAGIC + bytes([n_log2, R, P]) + secrets.token_bytes(SALT_LEN)
            self._key = _derive(passphrase, self._prefix[-SALT_LEN:], n_log2, R, P)
            self.conn = prepare(sqlite3.connect(":memory:"), file_backed=False)
            if not self.path.parent.exists():
                self.path.parent.mkdir(parents=True, mode=0o700)
            self.save()

    def _open_existing(self, passphrase: str) -> None:
        raw = self.path.read_bytes()
        if len(raw) < HEADER_LEN + 16 or raw[:len(MAGIC)] != MAGIC:
            raise VaultError("not an encrypted database file (or it is truncated)")
        n_log2, r, p = raw[len(MAGIC)], raw[len(MAGIC) + 1], raw[len(MAGIC) + 2]
        if not (10 <= n_log2 <= MAX_N_LOG2 and 1 <= r <= MAX_R and 1 <= p <= MAX_P):
            raise VaultError("unsupported key-stretching settings in this file")
        prefix, nonce, ciphertext = raw[:PREFIX_LEN], raw[PREFIX_LEN:HEADER_LEN], raw[HEADER_LEN:]
        key = _derive(passphrase, prefix[-SALT_LEN:], n_log2, r, p)
        try:
            plain = AESGCM(key).decrypt(nonce, ciphertext, prefix)
        except InvalidTag as e:
            raise WrongPassphrase("wrong passphrase, or the file was changed or damaged") from e
        conn = sqlite3.connect(":memory:")
        conn.deserialize(plain)
        self._prefix, self._key = prefix, key
        self.conn = prepare(conn, file_backed=False)

    def load_plain(self, data: bytes) -> None:
        """Replace the contents with a plain SQLite database image (used to encrypt an existing database)."""
        if self.conn is None:
            raise VaultError("already closed")
        image = bytearray(data)
        if len(image) > 19 and (image[18] == 2 or image[19] == 2):
            image[18] = image[19] = 1      # an image taken from a write-ahead-log database says so in its header; an in-memory one cannot use that
        conn = sqlite3.connect(":memory:")
        try:
            conn.deserialize(bytes(image))
            prepare(conn, file_backed=False)
        except BaseException:
            conn.close()
            raise
        self.conn.close()                  # only now: a bad image leaves the old contents usable
        self.conn = conn

    def save(self) -> None:
        if self.conn is None:
            raise VaultError("already closed")
        if self.conn.in_transaction:
            raise VaultError("commit or roll back before saving")
        plain = self.conn.serialize()
        nonce = secrets.token_bytes(NONCE_LEN)
        blob = self._prefix + nonce + AESGCM(self._key).encrypt(nonce, plain, self._prefix)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".vault-")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(blob)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def close(self) -> None:
        if self.conn is None:
            return
        if self.conn.in_transaction:
            self.conn.rollback()           # half-done work is never sealed into the file
        try:
            self.save()
        finally:
            self.conn.close()
            self.conn = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
