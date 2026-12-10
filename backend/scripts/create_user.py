"""Create (or reset) a local account from the command line.

    uv run python scripts/create_user.py <identifiant> [--admin] [--nom "Nom affiché"]

The password is asked interactively (never on the command line, so it stays out of shell history).
"""

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.models import QCUser
from app.db.session import get_db_engines
from app.services.auth import (
    check_password_policy,
    create_user,
    hash_password,
    normalize_username,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("username")
    parser.add_argument("--admin", action="store_true", help="rôle administrateur")
    parser.add_argument("--nom", default="", help="nom affiché")
    args = parser.parse_args()

    password = getpass.getpass("Mot de passe : ")
    if password != getpass.getpass("Confirmation : "):
        print("Les mots de passe ne correspondent pas.", file=sys.stderr)
        return 1
    check_password_policy(password)

    engines = get_db_engines()
    with engines.StagingSessionLocal() as session:
        key = normalize_username(args.username)
        existing = session.query(QCUser).filter(QCUser.username == key).one_or_none()
        if existing is not None:
            existing.password_hash = hash_password(password)
            existing.is_active = True
            if args.admin:
                existing.role = "admin"
            session.commit()
            print(f"Compte « {key} » mis à jour.")
        else:
            create_user(session, key, password, "admin" if args.admin else "reviewer", args.nom)
            print(f"Compte « {key} » créé.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
