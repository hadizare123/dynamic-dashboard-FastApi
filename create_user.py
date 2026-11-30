"""Create a user interactively from the project directory."""
from getpass import getpass
from sqlalchemy.exc import IntegrityError
from app.Directory.database import SessionLocal
from app.models.auth import User
from app.services.passwords import hash_password


def main():
    username = input("Username: ").strip().casefold()
    if not username or len(username) > 100:
        raise SystemExit("Username must contain 1-100 characters.")
    password = getpass("Password (12-256 characters): ")
    if password != getpass("Confirm password: "):
        raise SystemExit("Passwords do not match.")
    try:
        encoded = hash_password(password)
    except ValueError as exc:
        raise SystemExit(str(exc))
    with SessionLocal() as db:
        db.add(User(username=username, password_hash=encoded, is_admin=True))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise SystemExit("Username already exists.")
    print("User created.")


if __name__ == "__main__":
    main()
