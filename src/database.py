import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

DB_DIR = Path(__file__).resolve().parent.parent / "data"
DB_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DB_DIR / "app.db"

PBKDF2_ITERATIONS = 260_000


def hash_password(password: str) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> tuple[bool, bool]:
    """
    Verify password against stored hash.
    Returns (is_valid, needs_rehash).
    Supports legacy plaintext entries transparently and flags them for automatic upgrade.
    """
    if stored_hash.startswith("pbkdf2_sha256$"):
        try:
            _, iter_str, salt, expected_hex = stored_hash.split("$", 3)
            iters = int(iter_str)
            dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iters)
            valid = hmac.compare_digest(dk.hex(), expected_hex)
            return valid, (valid and iters < PBKDF2_ITERATIONS)
        except Exception:
            return False, False
    # Legacy plaintext fallback (constant-time compare) -> upgrade on login
    valid = hmac.compare_digest(password, stored_hash)
    return valid, valid


def get_connection():
    conn = sqlite3.connect(str(DB_PATH), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db():
    with get_connection() as conn:
        cursor = conn.cursor()
        # Users table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                name TEXT NOT NULL,
                role TEXT DEFAULT 'staff',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Activity Logs table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS activity_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                action TEXT NOT NULL,
                details TEXT NOT NULL,
                product_id TEXT,
                product_title TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Composite index for fast filtered activity log queries
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_activity_logs_user_id
            ON activity_logs (username, id DESC)
        """)
        conn.commit()

        # Check if default admin exists
        cursor.execute("SELECT COUNT(*) as count FROM users")
        if cursor.fetchone()["count"] == 0:
            cursor.execute("""
                INSERT INTO users (username, password, name, role)
                VALUES (?, ?, ?, ?)
            """, ("admin", hash_password("elhoda@2026"), "المدير العام", "admin"))
            conn.commit()


def authenticate_user(username: str, password: str) -> Optional[dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, username, password, name, role, created_at FROM users WHERE username = ?",
            (username.strip(),),
        )
        row = cursor.fetchone()
        if not row:
            return None
        is_valid, needs_rehash = verify_password(password.strip(), row["password"])
        if not is_valid:
            return None
        if needs_rehash:
            cursor.execute(
                "UPDATE users SET password = ? WHERE id = ?",
                (hash_password(password.strip()), row["id"]),
            )
            conn.commit()
        return {
            "id": row["id"],
            "username": row["username"],
            "name": row["name"],
            "role": row["role"],
            "created_at": row["created_at"],
        }


def get_user_by_username(username: str) -> Optional[dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, username, name, role, created_at FROM users WHERE username = ?",
            (username.strip(),),
        )
        row = cursor.fetchone()
        return dict(row) if row else None


def get_user_by_id(user_id: int) -> Optional[dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, username, name, role, created_at FROM users WHERE id = ?",
            (user_id,),
        )
        row = cursor.fetchone()
        return dict(row) if row else None


def list_users() -> list[dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, username, name, role, created_at FROM users ORDER BY id ASC")
        return [dict(r) for r in cursor.fetchall()]


def create_user(username: str, password: str, name: str, role: str = "staff") -> bool:
    safe_role = role.strip() if role.strip() in ("admin", "staff") else "staff"
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO users (username, password, name, role)
                VALUES (?, ?, ?, ?)
            """, (username.strip(), hash_password(password.strip()), name.strip(), safe_role))
            conn.commit()
            return True
    except sqlite3.IntegrityError:
        return False


def delete_user(user_id: int) -> bool:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT role FROM users WHERE id = ?", (user_id,))
        row = cursor.fetchone()
        if not row:
            return False
        # Prevent deleting the last admin
        if row["role"] == "admin":
            cursor.execute("SELECT COUNT(*) as count FROM users WHERE role = 'admin'")
            if cursor.fetchone()["count"] <= 1:
                return False
        cursor.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
        return True


def log_activity(
    username: str,
    action: str,
    details: str,
    product_id: Optional[str] = None,
    product_title: Optional[str] = None,
):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO activity_logs (username, action, details, product_id, product_title, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (username, action, details, product_id, product_title, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit()


def get_activity_logs(limit: int = 100, username_filter: Optional[str] = None) -> list[dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 500))
    with get_connection() as conn:
        cursor = conn.cursor()
        if username_filter and username_filter.strip() and username_filter != "all":
            cursor.execute("""
                SELECT id, username, action, details, product_id, product_title, created_at
                FROM activity_logs
                WHERE username = ?
                ORDER BY id DESC
                LIMIT ?
            """, (username_filter.strip(), safe_limit))
        else:
            cursor.execute("""
                SELECT id, username, action, details, product_id, product_title, created_at
                FROM activity_logs
                ORDER BY id DESC
                LIMIT ?
            """, (safe_limit,))
        return [dict(r) for r in cursor.fetchall()]


# Initialize database on load
init_db()
