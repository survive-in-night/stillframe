"""Initialize local secrets using the same password hasher as the application."""
import base64
import getpass
import os
from pathlib import Path
import secrets
import subprocess

def main():
    os.chdir(Path(__file__).resolve().parent)
    if Path(".env").exists():
        print("Existing .env preserved.")
        return
    password = getpass.getpass("Owner password (at least 12 characters): ")
    if len(password) < 12 or password != getpass.getpass("Repeat password: "):
        raise SystemExit("Use matching passwords of at least 12 characters.")
    subprocess.run(["docker", "build", "-t", "stillframe:local", "backend"], check=True)
    hashed = subprocess.check_output(["docker", "run", "--rm", "-i", "stillframe:local",
        "python", "-c", "import sys;from argon2 import PasswordHasher;print(PasswordHasher().hash(sys.stdin.read()))"],
        input=password.encode()).decode().strip()
    config = Path(".env.example").read_text().replace("OWNER_PASSWORD_HASH=", "OWNER_PASSWORD_HASH='" + hashed + "'")
    config = config.replace("GALLERY_KEY=", "GALLERY_KEY=" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())
    with open(os.open(".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as target:
        target.write(config)
    print("Ready. Run docker compose up -d --build.")

if __name__ == "__main__":
    main()
