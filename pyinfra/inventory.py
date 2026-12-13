import os
from pathlib import Path

# pyinfra's SSH client (paramiko) ignores IdentityAgent in ~/.ssh/config and only reads
# SSH_AUTH_SOCK, so point it at the 1Password SSH agent when that is running.
_1password_agent = Path.home() / "Library/Group Containers/2BUA8C4S2C.com.1password/t/agent.sock"
if _1password_agent.exists():
    os.environ["SSH_AUTH_SOCK"] = str(_1password_agent)

boat = [
    ("boat-zero3w.local", {"ssh_user": "chris"}),
]
