"""Create a user (e.g. the first administrator).

    python -m backend.scripts.create_user --email admin@example.com --role admin
    (the password is prompted; or pass --password-stdin to read it from stdin)
"""

import argparse
import asyncio
import getpass
import sys

from backend.auth.passwords import validate_password_strength
from backend.auth.service import ROLES, create_user
from backend.core.errors import ConflictError
from backend.db.session import get_database


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--email", required=True)
    parser.add_argument("--name")
    parser.add_argument("--role", choices=ROLES, default="user")
    parser.add_argument("--password-stdin", action="store_true")
    args = parser.parse_args()

    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\n")
    else:
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Repeat password: "):
            sys.exit("Passwords do not match.")
    problem = validate_password_strength(password)
    if problem:
        sys.exit(problem)

    database = get_database()
    try:
        async with database.session() as session:
            user = await create_user(session, email=args.email, password=password, role=args.role, name=args.name)
            await session.commit()
            print(f"Created {user.role} {user.email} ({user.id})")
    except ConflictError as exc:
        sys.exit(exc.message)
    finally:
        await database.dispose()


if __name__ == "__main__":
    asyncio.run(main())
