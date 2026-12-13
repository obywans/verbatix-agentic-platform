from datetime import UTC, datetime, timedelta

import bcrypt
import jwt

from app.config import get_settings

ALGO = "HS256"
_DUMMY = bcrypt.hashpw(b"dummy-password", bcrypt.gensalt(rounds=10)).decode()


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode()[:72], bcrypt.gensalt()).decode()


def verify_password(pw: str, hashed: str | None) -> bool:
    # always run a bcrypt check so unknown users cost the same as wrong passwords
    return bcrypt.checkpw(pw.encode()[:72], (hashed or _DUMMY).encode()) and hashed is not None


def create_token(user_id: int, role: str) -> str:
    s = get_settings()
    exp = datetime.now(UTC) + timedelta(minutes=s.access_token_minutes)
    return jwt.encode({"sub": str(user_id), "role": role, "exp": exp}, s.secret_key, algorithm=ALGO)


def decode_token(token: str) -> dict:
    return jwt.decode(token, get_settings().secret_key, algorithms=[ALGO], options={"require": ["exp", "sub"]})
