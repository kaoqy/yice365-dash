"""密码哈希与本地账号密码的可逆加密（仅依赖标准库）。

- 管理员密码：PBKDF2-HMAC-SHA256，不可逆。
- 学生账号密码：需要在上游登录时还原，使用 secret.key 做 HMAC-SHA256 CTR
  流加密 + HMAC 认证，密钥文件权限 0600。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from pathlib import Path

PBKDF2_ITERATIONS = 240_000
_KEY_BYTES = 32
_NONCE_BYTES = 16


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    if not isinstance(password, str) or not password:
        raise ValueError("密码不能为空")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${_b64e(salt)}${_b64e(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations_s, salt_s, digest_s = stored.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iterations_s)
        salt = _b64d(salt_s)
        expected = _b64d(digest_s)
    except (ValueError, TypeError):
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def load_or_create_key(path: Path) -> bytes:
    path = Path(path)
    if path.exists():
        raw = path.read_bytes()
        if len(raw) != _KEY_BYTES:
            raise ValueError(f"密钥文件长度异常：{path}")
        return raw
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(_KEY_BYTES)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, key)
    finally:
        os.close(fd)
    return key


def _subkeys(key: bytes) -> tuple[bytes, bytes]:
    enc_key = hmac.new(key, b"yice-enc", hashlib.sha256).digest()
    mac_key = hmac.new(key, b"yice-mac", hashlib.sha256).digest()
    return enc_key, mac_key


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out.extend(
            hmac.new(enc_key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        )
        counter += 1
    return bytes(out[:length])


def encrypt_text(key: bytes, plaintext: str) -> str:
    data = plaintext.encode("utf-8")
    nonce = secrets.token_bytes(_NONCE_BYTES)
    enc_key, mac_key = _subkeys(key)
    stream = _keystream(enc_key, nonce, len(data))
    ciphertext = bytes(a ^ b for a, b in zip(data, stream))
    tag = hmac.new(mac_key, b"v1" + nonce + ciphertext, hashlib.sha256).digest()
    return "v1:" + _b64e(nonce + ciphertext + tag)


def decrypt_text(key: bytes, token: str) -> str:
    if not token.startswith("v1:"):
        raise ValueError("密文版本不支持")
    raw = _b64d(token[3:])
    if len(raw) < _NONCE_BYTES + 32:
        raise ValueError("密文长度异常")
    nonce = raw[:_NONCE_BYTES]
    tag = raw[-32:]
    ciphertext = raw[_NONCE_BYTES:-32]
    enc_key, mac_key = _subkeys(key)
    expected = hmac.new(mac_key, b"v1" + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("密文校验失败")
    stream = _keystream(enc_key, nonce, len(ciphertext))
    return bytes(a ^ b for a, b in zip(ciphertext, stream)).decode("utf-8")
