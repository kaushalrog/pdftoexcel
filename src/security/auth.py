"""Role-Based Authentication & Session Security (Milestone 6)."""

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
from fastapi import Header, HTTPException

from src.db.sqlite_store import SQLiteStore

ROLES_HIERARCHY = {
    "viewer": 1,
    "reviewer": 2,
    "admin": 3,
}


class AuthManager:
    """PBKDF2-SHA256 password hashing + SQLite bearer sessions with role checks ('viewer', 'reviewer', 'admin')."""

    def __init__(self, store: SQLiteStore, enforce: Optional[bool] = None):
        self.store = store
        if enforce is None:
            self.enforce = os.getenv("ENABLE_AUTH", "false").lower() in ("1", "true", "yes")
        else:
            self.enforce = enforce

    @staticmethod
    def _hash_password(password: str, salt: str) -> str:
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
        return dk.hex()

    def create_user(self, username: str, password: str, role: str = "reviewer") -> None:
        if role not in ROLES_HIERARCHY:
            raise ValueError(f"Unsupported role: {role}")
        salt = secrets.token_hex(16)
        pw_hash = self._hash_password(password, salt)
        now = datetime.now(timezone.utc).isoformat()
        with self.store._lock, self.store._connect() as conn:
            conn.execute(
                """
                INSERT INTO users (username, password_hash, salt, role, active, created_at)
                VALUES (?, ?, ?, ?, 1, ?)
                ON CONFLICT(username) DO UPDATE SET
                    password_hash=excluded.password_hash, salt=excluded.salt, role=excluded.role, active=1
                """,
                (username, pw_hash, salt, role, now),
            )

    def authenticate(self, username: str, password: str, ttl_hours: int = 12) -> Optional[Dict[str, Any]]:
        with self.store._lock, self.store._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ? AND active = 1", (username,)).fetchone()
            if not row:
                return None
            expected = self._hash_password(password, row["salt"])
            if not hmac.compare_digest(expected, row["password_hash"]):
                return None
            token = secrets.token_urlsafe(32)
            now = datetime.now(timezone.utc)
            exp = now + timedelta(hours=ttl_hours)
            conn.execute(
                "INSERT INTO sessions (token, username, role, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
                (token, username, row["role"], now.isoformat(), exp.isoformat()),
            )
            return {"token": token, "username": username, "role": row["role"], "expires_at": exp.isoformat()}

    def verify_token(self, token: Optional[str]) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        with self.store._lock, self.store._connect() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE token = ?", (token,)).fetchone()
            if not row:
                return None
            if datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
                conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                return None
            return {"username": row["username"], "role": row["role"]}

    def logout(self, token: str) -> None:
        with self.store._lock, self.store._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))

    def require_user(
        self,
        min_role: str = "reviewer",
        authorization: Optional[str] = None,
        x_auth_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        token = x_auth_token
        if not token and authorization and authorization.lower().startswith("bearer "):
            token = authorization[7:].strip()
        session = self.verify_token(token)
        if session is None:
            if not self.enforce:
                return {"username": "local_reviewer", "role": "admin"}
            raise HTTPException(status_code=401, detail="Authentication required.")
        if ROLES_HIERARCHY.get(session["role"], 0) < ROLES_HIERARCHY.get(min_role, 99):
            raise HTTPException(status_code=403, detail=f"Role '{min_role}' or higher required.")
        return session
