"""Local provisioning. Passwords are prompted, never passed on the command line."""

import argparse
from getpass import getpass

from core.access import PERMISSIONS, Access
from core.services import Services
from storage.repository import Repository


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["init", "bootstrap-admin", "add-user"])
    parser.add_argument("--username")
    parser.add_argument("--role", choices=PERMISSIONS, default="viewer")
    args = parser.parse_args()
    repo = Repository()
    repo.initialize()
    access = Access(repo)
    if args.command == "init":
        print("Database initialized:", repo.path)
    elif args.command == "bootstrap-admin":
        username = args.username or input("New administrator username: ")
        password = getpass("New password (12+ characters): ")
        if password != getpass("Confirm password: "):
            raise ValueError("Passwords do not match")
        access.bootstrap_admin(username, password)
        print("Administrator created. Bootstrap is now disabled.")
    else:
        admin = input("Administrator username: ")
        token = access.login(admin, getpass("Administrator password: "))
        try:
            username = args.username or input("New username: ")
            password = getpass("New user password (12+ characters): ")
            Services(repo).create_user(token, username, password, args.role)
            print("User created:", username, args.role)
        finally:
            access.logout(token)


if __name__ == "__main__":
    main()
