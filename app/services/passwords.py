import hashlib
import hmac
import secrets


def hash_password(password):
    if len(password) < 12 or len(password) > 256:
        raise ValueError("رمز باید بین ۱۲ و ۲۵۶ نویسه باشد.")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=32768, r=8, p=3, maxmem=64 * 1024 * 1024)
    return "$".join(["scrypt", "32768", "8", "3", salt.hex(), digest.hex()])


def verify_password(password, encoded):
    try:
        algorithm, n, r, p, salt, expected = encoded.split("$")
        if algorithm != "scrypt" or (n, r, p) != ("32768", "8", "3") or len(password) > 256:
            return False
        actual = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt),
                                n=int(n), r=int(r), p=int(p), maxmem=64 * 1024 * 1024)
        return hmac.compare_digest(actual, bytes.fromhex(expected))
    except (ValueError, TypeError, AttributeError):
        return False
