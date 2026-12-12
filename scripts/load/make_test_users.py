#!/usr/bin/env python3
"""Make the load test's users in the copy of the stack, and write their sign-in tokens.

Run it from ``backend/`` with ``uv run python ../scripts/load/make_test_users.py ...``.
``DATABASE_URL`` must point at the copy's database.

In plain words, for K users it:

1. creates (once) an organisation named ``<prefix> load test``;
2. creates each user ``load-user-NNN@<prefix>.load-test.invalid`` in the copy's
   sign-in pool (Amazon Cognito) with a random password that is never shown or
   stored, and signs them in;
3. adds them to the organisation and lifts their own limits only, through the
   existing per-person override (the ``user quota`` ops command's
   ``set_quota``: 0 means "no limit" for runs at once and tasks a year);
4. writes their tokens to ``--out`` (outside the repository, readable only by
   you). ``run_load.py`` renews them from there; nothing prints them.

Guards: it refuses an empty or malformed ``--prefix``, a database whose name or
server does not carry the prefix, and a pool that is not the one the copy's own
settings name (``/<prefix>/policy_atlas_v3/auth/user_pool_id`` in AWS Parameter
Store). So it cannot touch staging's or production's real users.

On a laptop (``--dev-issuer DIR``) it signs tokens with the local development
issuer instead of Cognito, for a load run against a local stack.

Needs from the copy's settings: sign-in with an authenticator app off
(``sign_in.mfa`` ``off``), and the app client allowing
``ALLOW_ADMIN_USER_PASSWORD_AUTH``; otherwise a script cannot sign in.
"""

# ruff: noqa: T201  (a script prints its report)
from __future__ import annotations

import argparse
import contextlib
import json
import os
import secrets
import string
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from guards import Refused, check_database, check_prefix  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
DEFAULT_OUT = Path.home() / ".policy_atlas_load" / "tokens.json"


def check_out_path(path: Path) -> Path:
    """Refuse a tokens file inside the repository (it could be committed)."""
    resolved = path.expanduser().resolve()
    if resolved.is_relative_to(REPO):
        raise Refused(f"{path} is inside the repository; write the tokens elsewhere")
    return resolved


def check_pool(ssm: Any, *, prefix: str, pool_id: str) -> str:
    """Refuse a pool that is not the copy's own, and return the copy's app client id.

    Args:
        ssm: An AWS Parameter Store client.
        prefix: The checked prefix.
        pool_id: The pool to use.

    Returns:
        The copy's app client id.

    Raises:
        Refused: The copy's settings name another pool, or none.
    """
    base = f"/{prefix}/policy_atlas_v3/auth"
    try:
        expected = ssm.get_parameter(Name=f"{base}/user_pool_id")["Parameter"]["Value"]
        client_id = ssm.get_parameter(Name=f"{base}/client_id")["Parameter"]["Value"]
    except ssm.exceptions.ParameterNotFound:
        raise Refused(f"no copy with the prefix {prefix!r}: {base}/user_pool_id is unset") from None
    if expected != pool_id:
        raise Refused(f"pool {pool_id} is not the copy's pool ({base}/user_pool_id)")
    return str(client_id)


def _password() -> str:
    alphabet = string.ascii_letters + string.digits
    return "Aa1!" + "".join(secrets.choice(alphabet) for _ in range(28))


def cognito_user(cognito: Any, *, pool_id: str, client_id: str, email: str) -> dict[str, Any]:
    """Create (or reuse) one user, give them a new password, and sign them in.

    Returns:
        ``sub`` and the tokens.
    """
    with contextlib.suppress(cognito.exceptions.UsernameExistsException):
        cognito.admin_create_user(
            UserPoolId=pool_id,
            Username=email,
            UserAttributes=[
                {"Name": "email", "Value": email},
                {"Name": "email_verified", "Value": "true"},
            ],
            MessageAction="SUPPRESS",
        )
    password = _password()
    cognito.admin_set_user_password(
        UserPoolId=pool_id, Username=email, Password=password, Permanent=True
    )
    answer = cognito.admin_initiate_auth(
        UserPoolId=pool_id,
        ClientId=client_id,
        AuthFlow="ADMIN_USER_PASSWORD_AUTH",
        AuthParameters={"USERNAME": email, "PASSWORD": password},
    )
    if "AuthenticationResult" not in answer:
        raise SystemExit(
            f"sign-in asked for {answer.get('ChallengeName')}: set the copy's sign_in.mfa to off"
        )
    result = answer["AuthenticationResult"]
    attributes = cognito.admin_get_user(UserPoolId=pool_id, Username=email)["UserAttributes"]
    sub = next(a["Value"] for a in attributes if a["Name"] == "sub")
    return {
        "sub": sub,
        "access_token": result["AccessToken"],
        "refresh_token": result["RefreshToken"],
        "expires_at": time.time() + int(result["ExpiresIn"]),
    }


def dev_user(issuer_dir: Path, *, sub: str, client_id: str) -> dict[str, Any]:
    """Sign a 12-hour token for ``sub`` with the local development issuer."""
    token = subprocess.run(
        [
            sys.executable, "-m", "policy_atlas.api.dev_issuer", "mint", "--dir", str(issuer_dir),
            "--sub", sub, "--client-id", client_id, "--ttl", "43200",
        ],
        check=True, capture_output=True, text=True,
    ).stdout.strip().splitlines()[-1]
    return {"sub": sub, "access_token": token, "expires_at": time.time() + 43200}


def enrol(engine: Any, *, prefix: str, users: list[tuple[str, str, str]]) -> None:
    """Put the users in the load-test organisation and lift their own limits.

    Args:
        engine: The copy's database.
        prefix: The checked prefix.
        users: ``(sub, email, label)`` for each user.
    """
    from policy_atlas.ops import commands

    name = f"{prefix} load test"
    with engine.begin() as conn:
        try:
            org = commands.resolve_organisation(conn, name)
        except commands.OpsError:
            org = commands.create_organisation(conn, name=name)
        for sub, email, label in users:
            commands._enrol(conn, sub=sub, email=email, display_name=label, org=org)
            # 0 is "no limit"; this person's override only, nobody else's.
            commands.set_quota(conn, user_id=sub, task_quota_per_year=0, runs_per_user=0)


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and make the users."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--prefix", required=True, help="the copy's name prefix")
    parser.add_argument("--count", type=int, required=True, help="how many users")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="the tokens file")
    parser.add_argument("--pool-id", default=os.environ.get("LOAD_USER_POOL_ID"))
    parser.add_argument("--region", default=os.environ.get("AWS_REGION", "eu-west-2"))
    parser.add_argument("--dev-issuer", type=Path, help="laptop only: the dev issuer folder")
    parser.add_argument("--client-id", default="policy-atlas-dev", help="with --dev-issuer")
    args = parser.parse_args(argv)

    prefix = check_prefix(args.prefix)
    out = check_out_path(args.out)
    database_url = os.environ.get("DATABASE_URL", "")
    check_database(database_url, prefix)
    if args.dev_issuer is None and not args.pool_id:
        raise SystemExit("give --pool-id (or LOAD_USER_POOL_ID), or --dev-issuer on a laptop")

    sign_in: Any
    if args.dev_issuer is not None:
        def sign_in(email: str, label: str) -> dict[str, Any]:
            return dev_user(args.dev_issuer, sub=f"{prefix}-{label}", client_id=args.client_id)
        client_id, region = args.client_id, None
    else:
        import boto3

        client_id = check_pool(
            boto3.client("ssm", region_name=args.region), prefix=prefix, pool_id=args.pool_id
        )
        cognito = boto3.client("cognito-idp", region_name=args.region)
        region = args.region

        def sign_in(email: str, label: str) -> dict[str, Any]:
            return cognito_user(cognito, pool_id=args.pool_id, client_id=client_id, email=email)

    entries = []
    for number in range(1, args.count + 1):
        label = f"load-user-{number:03d}"
        email = f"{label}@{prefix}.load-test.invalid"
        signed = sign_in(email, label)
        entries.append({"label": label, "email": email, "client_id": client_id,
                        "region": region, **signed})

    from sqlalchemy import create_engine

    engine = create_engine(database_url)
    enrol(engine, prefix=prefix, users=[(e["sub"], e["email"], e["label"]) for e in entries])
    out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    out.write_text(json.dumps({"made_at": datetime.now(UTC).isoformat(), "users": entries}))
    out.chmod(0o600)
    print(f"{len(entries)} users in '{prefix} load test', limits lifted; tokens in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
