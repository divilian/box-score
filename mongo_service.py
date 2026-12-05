import subprocess

from pymongo.uri_parser import parse_uri


DEFAULT_URI = "mongodb://localhost:27017/"


def start_local_mongod(uri, client, connection_error):
    """Recover a failed connection to the standard local MongoDB service."""
    if not uri.startswith("mongodb://"):
        raise connection_error
    hosts = parse_uri(uri)["nodelist"]
    if len(hosts) != 1 or hosts[0] not in {
        ("localhost", 27017), ("127.0.0.1", 27017), ("::1", 27017)
    }:
        raise connection_error

    try:
        subprocess.run(["systemctl", "--no-ask-password", "start", "mongod.service"],
                       check=True, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        detail = getattr(exc, "stderr", None) or str(exc)
        raise RuntimeError(f"Could not start mongod.service: {detail.strip()}") from exc
    client.admin.command("ping")
