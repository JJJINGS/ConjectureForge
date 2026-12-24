"""Zero-Trust Multi-Tenant Security Engine for ConjectureForge Web Studio.

Implements:
1. OWASP-grade password hashing (`PBKDF2-HMAC-SHA256`, 310,000 iterations, 16-byte random salt, constant-time verify).
2. Zero-Knowledge Password-Derived Vault Encryption (`AES-256-GCM` via OpenSSL `libcrypto` with AAD binding
   per `user_id`, plus pure-Python `HMAC-SHA256 + SHA256-CTR` AEAD fallback) — saved API keys cannot be decrypted
   from the SQLite database on disk without the user's plaintext login password.
3. Hashed Session Tokens (`SHA-256(cookie)`), `HttpOnly; SameSite=Strict` cookies, and `X-CSRF-Token` enforcement.
4. Per-IP Sliding-Window Brute-Force Login Rate Limiter.
5. Automatic Secret Redactor (`redact_secrets`) scrubbing API keys & tokens from logs, errors, and reports.
6. Per-User Isolated `0700` Sandbox `HOME` directories (`~/.conjecture_forge/tenants/<user_id>/`).
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.util
import hashlib
import hmac
import os
import re
import secrets
import shutil
import stat
import struct
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from conjecture_forge.config import DEFAULT_HOME


PBKDF2_AUTH_ITERATIONS = 310_000
PBKDF2_VAULT_ITERATIONS = 210_000


# ---------------------------------------------------------------------------
# 1. Password Hashing & Vault Key Derivation
# ---------------------------------------------------------------------------

def hash_password(password: str, salt: Optional[bytes] = None) -> Tuple[str, str]:
    """Returns `(password_hash_b64, salt_b64)` using PBKDF2-HMAC-SHA256 (310k iterations)."""
    raw_salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), raw_salt, PBKDF2_AUTH_ITERATIONS, dklen=32)
    return base64.b64encode(dk).decode("ascii"), base64.b64encode(raw_salt).decode("ascii")


def verify_password(password: str, expected_hash_b64: str, salt_b64: str) -> bool:
    try:
        raw_salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(expected_hash_b64.encode("ascii"))
    except Exception:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), raw_salt, PBKDF2_AUTH_ITERATIONS, dklen=32)
    return hmac.compare_digest(dk, expected)


def derive_vault_key(password: str, vault_salt_b64: str) -> bytes:
    """Derives a 32-byte AES-256 key from the user's login password (held strictly in volatile RAM)."""
    raw_salt = base64.b64decode(vault_salt_b64.encode("ascii"))
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), raw_salt, PBKDF2_VAULT_ITERATIONS, dklen=32)


# ---------------------------------------------------------------------------
# 2. Authenticated Encryption (`AES-256-GCM` via OpenSSL libcrypto + AEAD fallback)
# ---------------------------------------------------------------------------

def _load_libcrypto():
    lib_path = ctypes.util.find_library("crypto")
    candidates = [p for p in [lib_path, "libcrypto.so.3", "libcrypto.so.1.1", "libcrypto.dylib"] if p]
    for cand in candidates:
        try:
            lib = ctypes.CDLL(cand)
            if hasattr(lib, "EVP_aes_256_gcm") and hasattr(lib, "EVP_CIPHER_CTX_new"):
                lib.EVP_CIPHER_CTX_new.restype = ctypes.c_void_p
                lib.EVP_CIPHER_CTX_free.argtypes = [ctypes.c_void_p]
                lib.EVP_aes_256_gcm.restype = ctypes.c_void_p
                lib.EVP_EncryptInit_ex.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    ctypes.c_char_p,
                    ctypes.c_char_p,
                ]
                lib.EVP_EncryptUpdate.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_char_p,
                    ctypes.POINTER(ctypes.c_int),
                    ctypes.c_char_p,
                    ctypes.c_int,
                ]
                lib.EVP_EncryptFinal_ex.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_char_p,
                    ctypes.POINTER(ctypes.c_int),
                ]
                lib.EVP_DecryptInit_ex.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    ctypes.c_char_p,
                    ctypes.c_char_p,
                ]
                lib.EVP_DecryptUpdate.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_char_p,
                    ctypes.POINTER(ctypes.c_int),
                    ctypes.c_char_p,
                    ctypes.c_int,
                ]
                lib.EVP_DecryptFinal_ex.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_char_p,
                    ctypes.POINTER(ctypes.c_int),
                ]
                lib.EVP_CIPHER_CTX_ctrl.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.c_void_p,
                ]
                return lib
        except Exception:
            continue
    return None


_LIBCRYPTO = _load_libcrypto()
_EVP_CTRL_GCM_SET_IVLEN = 0x9
_EVP_CTRL_GCM_GET_TAG = 0x10
_EVP_CTRL_GCM_SET_TAG = 0x11


def encrypt_secret(key_32: bytes, plaintext: str, aad: str = "") -> str:
    """Encrypts `plaintext` with AES-256-GCM bound to `aad` (e.g. `user_id|provider`)."""
    if len(key_32) != 32:
        raise ValueError("Vault key must be 32 bytes")
    pt = plaintext.encode("utf-8")
    aad_bytes = aad.encode("utf-8")
    nonce = secrets.token_bytes(12)

    if _LIBCRYPTO is not None:
        ctx = _LIBCRYPTO.EVP_CIPHER_CTX_new()
        if not ctx:
            raise RuntimeError("EVP_CIPHER_CTX_new failed")
        try:
            cipher = _LIBCRYPTO.EVP_aes_256_gcm()
            if _LIBCRYPTO.EVP_EncryptInit_ex(ctx, cipher, None, None, None) != 1:
                raise RuntimeError("EVP_EncryptInit_ex cipher failed")
            if _LIBCRYPTO.EVP_CIPHER_CTX_ctrl(ctx, _EVP_CTRL_GCM_SET_IVLEN, len(nonce), None) != 1:
                raise RuntimeError("GCM set IV len failed")
            if _LIBCRYPTO.EVP_EncryptInit_ex(ctx, None, None, key_32, nonce) != 1:
                raise RuntimeError("EVP_EncryptInit_ex key/iv failed")
            out_len = ctypes.c_int(0)
            if aad_bytes:
                if _LIBCRYPTO.EVP_EncryptUpdate(ctx, None, ctypes.byref(out_len), aad_bytes, len(aad_bytes)) != 1:
                    raise RuntimeError("GCM AAD update failed")
            out_buf = ctypes.create_string_buffer(len(pt) + 16)
            if _LIBCRYPTO.EVP_EncryptUpdate(ctx, out_buf, ctypes.byref(out_len), pt, len(pt)) != 1:
                raise RuntimeError("GCM encrypt update failed")
            ct_len = out_len.value
            fin_buf = ctypes.create_string_buffer(16)
            fin_len = ctypes.c_int(0)
            if _LIBCRYPTO.EVP_EncryptFinal_ex(ctx, fin_buf, ctypes.byref(fin_len)) != 1:
                raise RuntimeError("GCM encrypt final failed")
            ct = out_buf.raw[:ct_len] + fin_buf.raw[: fin_len.value]
            tag_buf = ctypes.create_string_buffer(16)
            if _LIBCRYPTO.EVP_CIPHER_CTX_ctrl(ctx, _EVP_CTRL_GCM_GET_TAG, 16, tag_buf) != 1:
                raise RuntimeError("GCM get tag failed")
            blob = b"GCM1" + nonce + tag_buf.raw[:16] + ct
            return base64.urlsafe_b64encode(blob).decode("ascii")
        finally:
            _LIBCRYPTO.EVP_CIPHER_CTX_free(ctx)

    # Portable Encrypt-then-MAC AEAD fallback (SHA256-CTR + HMAC-SHA256)
    enc_k = hmac.new(key_32, b"enc", hashlib.sha256).digest()
    mac_k = hmac.new(key_32, b"mac", hashlib.sha256).digest()
    ct = _sha256_ctr_xor(enc_k, nonce, pt)
    tag = hmac.new(mac_k, b"CTR1" + nonce + aad_bytes + ct, hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(b"CTR1" + nonce + tag + ct).decode("ascii")


def decrypt_secret(key_32: bytes, token_b64: str, aad: str = "") -> str:
    """Decrypts & authenticates an AES-256-GCM secret; raises ValueError on tampering or wrong key."""
    if len(key_32) != 32:
        raise ValueError("Vault key must be 32 bytes")
    raw = base64.urlsafe_b64decode(token_b64.encode("ascii"))
    if len(raw) < 32:
        raise ValueError("Invalid encrypted blob")
    magic, nonce, tag, ct = raw[:4], raw[4:16], raw[16:32], raw[32:]
    aad_bytes = aad.encode("utf-8")

    if magic == b"GCM1":
        if _LIBCRYPTO is None:
            raise RuntimeError("OpenSSL libcrypto unavailable to decrypt GCM1 blob")
        ctx = _LIBCRYPTO.EVP_CIPHER_CTX_new()
        if not ctx:
            raise RuntimeError("EVP_CIPHER_CTX_new failed")
        try:
            cipher = _LIBCRYPTO.EVP_aes_256_gcm()
            if _LIBCRYPTO.EVP_DecryptInit_ex(ctx, cipher, None, None, None) != 1:
                raise ValueError("GCM init failed")
            if _LIBCRYPTO.EVP_CIPHER_CTX_ctrl(ctx, _EVP_CTRL_GCM_SET_IVLEN, len(nonce), None) != 1:
                raise ValueError("GCM IV len failed")
            if _LIBCRYPTO.EVP_DecryptInit_ex(ctx, None, None, key_32, nonce) != 1:
                raise ValueError("GCM key init failed")
            out_len = ctypes.c_int(0)
            if aad_bytes:
                if _LIBCRYPTO.EVP_DecryptUpdate(ctx, None, ctypes.byref(out_len), aad_bytes, len(aad_bytes)) != 1:
                    raise ValueError("GCM AAD failed")
            out_buf = ctypes.create_string_buffer(len(ct) + 16)
            if _LIBCRYPTO.EVP_DecryptUpdate(ctx, out_buf, ctypes.byref(out_len), ct, len(ct)) != 1:
                raise ValueError("GCM decrypt failed")
            pt_len = out_len.value
            tag_buf = ctypes.create_string_buffer(tag, 16)
            if _LIBCRYPTO.EVP_CIPHER_CTX_ctrl(ctx, _EVP_CTRL_GCM_SET_TAG, 16, tag_buf) != 1:
                raise ValueError("GCM set tag failed")
            fin_buf = ctypes.create_string_buffer(16)
            fin_len = ctypes.c_int(0)
            if _LIBCRYPTO.EVP_DecryptFinal_ex(ctx, fin_buf, ctypes.byref(fin_len)) != 1:
                raise ValueError("AES-256-GCM authentication failed (wrong key or tampered ciphertext)")
            pt = out_buf.raw[:pt_len] + fin_buf.raw[: fin_len.value]
            return pt.decode("utf-8")
        finally:
            _LIBCRYPTO.EVP_CIPHER_CTX_free(ctx)

    if magic == b"CTR1":
        enc_k = hmac.new(key_32, b"enc", hashlib.sha256).digest()
        mac_k = hmac.new(key_32, b"mac", hashlib.sha256).digest()
        expected = hmac.new(mac_k, b"CTR1" + nonce + aad_bytes + ct, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(tag, expected):
            raise ValueError("AEAD MAC verification failed")
        return _sha256_ctr_xor(enc_k, nonce, ct).decode("utf-8")

    raise ValueError("Unsupported cipher header")


def _sha256_ctr_xor(key: bytes, nonce: bytes, data: bytes) -> bytes:
    out = bytearray(len(data))
    blocks = (len(data) + 31) // 32
    for counter in range(blocks):
        ks = hashlib.sha256(key + nonce + struct.pack(">Q", counter)).digest()
        start = counter * 32
        end = min(len(data), start + 32)
        for i in range(start, end):
            out[i] = data[i] ^ ks[i - start]
    return bytes(out)


def mask_api_key(secret: str) -> str:
    s = secret.strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "••••••••"
    return f"{s[:4]}••••{s[-3:]}"


# ---------------------------------------------------------------------------
# 3. Secret Redaction & Per-Tenant Sandbox Isolation
# ---------------------------------------------------------------------------

_SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"),
    re.compile(r"\bya29\.[A-Za-z0-9._\-]{16,}\b"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]{12,}"),
    re.compile(r"(?i)([?&]key=)[A-Za-z0-9._\-]{10,}"),
)


def redact_secrets(text: str, explicit_secrets: Optional[Iterable[str]] = None) -> str:
    if not text:
        return text
    cleaned = text
    if explicit_secrets:
        for sec in explicit_secrets:
            s = (sec or "").strip()
            if len(s) >= 6:
                cleaned = cleaned.replace(s, "[REDACTED_SECRET]")
    cleaned = _SECRET_PATTERNS[0].sub("sk-[REDACTED]", cleaned)
    cleaned = _SECRET_PATTERNS[1].sub("AIza[REDACTED]", cleaned)
    cleaned = _SECRET_PATTERNS[2].sub("ya29.[REDACTED]", cleaned)
    cleaned = _SECRET_PATTERNS[3].sub(r"\1[REDACTED]", cleaned)
    cleaned = _SECRET_PATTERNS[4].sub(r"\1[REDACTED]", cleaned)
    return cleaned


def get_tenant_home(user_id: str) -> Path:
    safe_uid = "".join(c for c in user_id if c.isalnum() or c in ("_", "-"))
    if not safe_uid:
        raise ValueError("Invalid tenant user_id")
    tdir = DEFAULT_HOME / "tenants" / safe_uid
    tdir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(tdir, stat.S_IRWXU)  # strict 0700 owner-only
    except OSError:
        pass
    return tdir


def wipe_tenant_home(user_id: str) -> None:
    safe_uid = "".join(c for c in user_id if c.isalnum() or c in ("_", "-"))
    if not safe_uid:
        return
    tdir = DEFAULT_HOME / "tenants" / safe_uid
    if tdir.exists():
        shutil.rmtree(tdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# 4. In-Memory Active Session & Vault Key Store + Login Rate Limiter
# ---------------------------------------------------------------------------

@dataclass
class ActiveSession:
    token_hash: str
    user_id: str
    username: str
    csrf_token: str
    vault_key: bytes  # Kept ONLY in volatile server RAM; zeroed/dropped on logout!
    is_guest: bool = False
    expires_at: float = 0.0
    ephemeral_keys: Dict[str, str] = field(default_factory=dict)


class SessionVaultRegistry:
    """Holds active authenticated web sessions & their password-derived RAM vault keys."""

    SESSION_TTL_SEC = 12 * 3600  # 12 hours

    def __init__(self) -> None:
        self._sessions: Dict[str, ActiveSession] = {}
        self._lock = threading.Lock()

    @staticmethod
    def hash_token(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    def create_session(
        self,
        user_id: str,
        username: str,
        vault_key: bytes,
        is_guest: bool = False,
    ) -> Tuple[str, ActiveSession]:
        raw_token = secrets.token_urlsafe(32)
        th = self.hash_token(raw_token)
        csrf = secrets.token_urlsafe(24)
        sess = ActiveSession(
            token_hash=th,
            user_id=user_id,
            username=username,
            csrf_token=csrf,
            vault_key=vault_key,
            is_guest=is_guest,
            expires_at=time.time() + self.SESSION_TTL_SEC,
        )
        with self._lock:
            self._purge_expired_locked()
            self._sessions[th] = sess
        return raw_token, sess

    def get_session(self, raw_token: str) -> Optional[ActiveSession]:
        if not raw_token:
            return None
        th = self.hash_token(raw_token)
        with self._lock:
            sess = self._sessions.get(th)
            if not sess:
                return None
            if time.time() >= sess.expires_at:
                self._sessions.pop(th, None)
                return None
            return sess

    def destroy_session(self, raw_token: str) -> Optional[ActiveSession]:
        if not raw_token:
            return None
        th = self.hash_token(raw_token)
        with self._lock:
            sess = self._sessions.pop(th, None)
        if sess:
            sess.ephemeral_keys.clear()
        return sess

    def destroy_all_for_user(self, user_id: str) -> None:
        with self._lock:
            to_del = [k for k, v in self._sessions.items() if v.user_id == user_id]
            for k in to_del:
                s = self._sessions.pop(k, None)
                if s:
                    s.ephemeral_keys.clear()

    def _purge_expired_locked(self) -> None:
        now = time.time()
        expired = [k for k, s in self._sessions.items() if now >= s.expires_at]
        for k in expired:
            self._sessions.pop(k, None)


class LoginRateLimiter:
    """Sliding-window brute-force limiter (max 10 failed auth attempts per IP per 5 minutes)."""

    def __init__(self, max_failures: int = 10, window_sec: int = 300) -> None:
        self.max_failures = max_failures
        self.window_sec = window_sec
        self._failures: Dict[str, List[float]] = {}
        self._lock = threading.Lock()

    def is_allowed(self, ip: str) -> bool:
        now = time.monotonic()
        with self._lock:
            arr = [t for t in self._failures.get(ip, []) if now - t < self.window_sec]
            self._failures[ip] = arr
            return len(arr) < self.max_failures

    def record_failure(self, ip: str) -> None:
        now = time.monotonic()
        with self._lock:
            arr = [t for t in self._failures.get(ip, []) if now - t < self.window_sec]
            arr.append(now)
            self._failures[ip] = arr

    def clear(self, ip: str) -> None:
        with self._lock:
            self._failures.pop(ip, None)
