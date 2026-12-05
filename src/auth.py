"""SQLite-backed user accounts, salted scrypt password hashing, and session tokens."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class UserProfile:
    """Authenticated user account metadata (never exposes password hash)."""

    user_id: int
    email: str
    full_name: str
    role: str
    organization: str
    created_at: str


def _hash_password(password: str, salt_hex: Optional[str] = None) -> str:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=16384,
        r=8,
        p=1,
        dklen=32,
    )
    return f"{salt.hex()}${derived.hex()}"


def _verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt_hex, expected_hex = stored_hash.split("$", 1)
    except ValueError:
        return False
    candidate = _hash_password(password, salt_hex=salt_hex)
    return hmac.compare_digest(candidate, f"{salt_hex}${expected_hex}")


class AuthStore:
    """Thread-safe SQLite store for user registration, login, sessions, and workspaces."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL UNIQUE,
                    full_name TEXT NOT NULL,
                    role TEXT NOT NULL,
                    organization TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    expires_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS user_workspaces (
                    user_id INTEGER PRIMARY KEY,
                    state_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                );
                """
            )

    def create_user(
        self,
        *,
        email: str,
        full_name: str,
        password: str,
        role: str = "Portfolio Manager",
        organization: str = "Fixed Income Desk",
    ) -> tuple[UserProfile, str]:
        norm_email = email.strip().lower()
        clean_name = full_name.strip()
        if "@" not in norm_email or len(norm_email) < 5:
            raise ValueError("Please enter a valid email address")
        if len(clean_name) < 2:
            raise ValueError("Full name must be at least 2 characters")
        if len(password) < 6:
            raise ValueError("Password must be at least 6 characters")

        now_iso = datetime.now(timezone.utc).isoformat()
        pw_hash = _hash_password(password)

        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM users WHERE email = ?", (norm_email,)
            ).fetchone()
            if existing is not None:
                raise ValueError("An account with this email already exists")

            cur = conn.execute(
                """
                INSERT INTO users (email, full_name, role, organization, password_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (norm_email, clean_name, role.strip() or "Portfolio Manager", organization.strip() or "Fixed Income Desk", pw_hash, now_iso),
            )
            user_id = int(cur.lastrowid)
            token = self._issue_session_locked(conn, user_id)

        return (
            UserProfile(
                user_id=user_id,
                email=norm_email,
                full_name=clean_name,
                role=role.strip() or "Portfolio Manager",
                organization=organization.strip() or "Fixed Income Desk",
                created_at=now_iso,
            ),
            token,
        )

    def authenticate(self, email: str, password: str) -> tuple[UserProfile, str]:
        norm_email = email.strip().lower()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE email = ?", (norm_email,)
            ).fetchone()
            if row is None or not _verify_password(password, row["password_hash"]):
                raise ValueError("Invalid email or password")
            token = self._issue_session_locked(conn, int(row["id"]))
            return (
                UserProfile(
                    user_id=int(row["id"]),
                    email=row["email"],
                    full_name=row["full_name"],
                    role=row["role"],
                    organization=row["organization"],
                    created_at=row["created_at"],
                ),
                token,
            )

    def _issue_session_locked(self, conn: sqlite3.Connection, user_id: int) -> str:
        token = secrets.token_urlsafe(32)
        expires = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
        conn.execute(
            "INSERT INTO sessions (token, user_id, expires_at) VALUES (?, ?, ?)",
            (token, user_id, expires),
        )
        return token

    def get_user_by_token(self, token: Optional[str]) -> Optional[UserProfile]:
        if not token:
            return None
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT u.id, u.email, u.full_name, u.role, u.organization, u.created_at, s.expires_at
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token = ?
                """,
                (token,),
            ).fetchone()
            if row is None:
                return None
            if row["expires_at"] < now_iso:
                conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                return None
            return UserProfile(
                user_id=int(row["id"]),
                email=row["email"],
                full_name=row["full_name"],
                role=row["role"],
                organization=row["organization"],
                created_at=row["created_at"],
            )

    def revoke_token(self, token: Optional[str]) -> None:
        if not token:
            return
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))

    def update_profile(
        self,
        user_id: int,
        *,
        full_name: Optional[str] = None,
        role: Optional[str] = None,
        organization: Optional[str] = None,
    ) -> UserProfile:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None:
                raise ValueError("User not found")
            new_name = full_name.strip() if full_name and full_name.strip() else row["full_name"]
            new_role = role.strip() if role and role.strip() else row["role"]
            new_org = organization.strip() if organization and organization.strip() else row["organization"]
            conn.execute(
                "UPDATE users SET full_name = ?, role = ?, organization = ? WHERE id = ?",
                (new_name, new_role, new_org, user_id),
            )
            return UserProfile(
                user_id=user_id,
                email=row["email"],
                full_name=new_name,
                role=new_role,
                organization=new_org,
                created_at=row["created_at"],
            )

    def load_workspace_json(self, user_id: int) -> Optional[str]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT state_json FROM user_workspaces WHERE user_id = ?", (user_id,)
            ).fetchone()
            return row["state_json"] if row is not None else None

    def save_workspace_json(self, user_id: int, state_json: str) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_workspaces (user_id, state_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET state_json = excluded.state_json, updated_at = excluded.updated_at
                """,
                (user_id, state_json, now_iso),
            )
