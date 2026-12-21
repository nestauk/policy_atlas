#!/usr/bin/env python3
"""Remove the load test's temporary copy of the stack, and what AWS keeps after it.

Usage (from the repository root, signed in to the staging account):

    python3 scripts/load/remove_copy.py --env-name ENV --prefix P           # print the steps
    python3 scripts/load/remove_copy.py --env-name ENV --prefix P --apply   # run them

In plain words: the copy is the same set of CloudFormation stacks as staging, with
every name starting with the prefix. Deleting the stacks (``cdk destroy``) removes
almost everything, but some things are kept on purpose, so a mistake cannot lose
data: the sign-in pool, the uploads bucket, the database's final snapshot and some
log groups. This script lists every step, in order, and with ``--apply`` runs them:

1. read the copy's sign-in pool id before its stack goes;
2. turn off the database's deletion protection;
3. ``cdk destroy`` the stacks, newest first: migrate, app, database, certificates,
   network;
4. delete what was kept: the sign-in pool, the uploads bucket (and the test-document
   bucket, if one was named), the database's final snapshots, the log groups and the
   Parameter Store values under the prefix.

Every name comes from the prefix, or from the copy's own entry in
``infra/pa_config.json``. It refuses an empty or malformed prefix, an environment
whose ``name_prefix`` in the config is not this prefix (so staging and production,
whose prefix is empty, can never match), and a bucket whose name lacks the prefix. It
deletes no row of any task: the copy's database goes whole, and nothing outside the
copy is touched.
"""

# ruff: noqa: T201  (a script prints its report)
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from guards import Refused, check_prefix  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
CDK = "npx cdk@2.1133.0"
#: The stacks, in the order they are destroyed (the reverse of how they are built).
STACKS = (
    "PaV3MigrateStack", "PaV3AppStack", "PaV3DatabaseStack", "PaV3CertStack", "PaV3NetworkStack",
)


def _bucket(name: str | None, prefix: str, what: str) -> str | None:
    if name and prefix not in name:
        raise Refused(f"the {what} {name!r} does not carry the prefix {prefix!r}")
    return name


def steps(
    *,
    env_name: str,
    prefix: str,
    config: dict[str, dict],
    documents_bucket: str | None = None,
) -> list[str]:
    """The removal, as shell lines (run in order with ``set -euo pipefail``).

    Args:
        env_name: The copy's environment name in the infra config.
        prefix: The copy's name prefix.
        config: ``infra/pa_config.json``.
        documents_bucket: The bucket of test documents, if one was made.

    Returns:
        The lines.

    Raises:
        Refused: A guard failed (see the module docstring).
    """
    prefix = check_prefix(prefix)
    entry = config.get(env_name)
    if entry is None:
        raise Refused(f"no environment {env_name!r} in infra/pa_config.json")
    if entry.get("name_prefix") != prefix:
        raise Refused(
            f"environment {env_name!r} has name_prefix {entry.get('name_prefix')!r}, not {prefix!r}"
        )
    region = entry.get("aws_region", "eu-west-2")
    uploads = _bucket(
        entry["policy_atlas_config"]["backend"].get("upload_bucket_name"), prefix, "uploads bucket"
    )
    documents = _bucket(documents_bucket, prefix, "documents bucket")
    cluster = f"{prefix}-policy-atlas-v3-db-cluster"
    aws = f"aws --region {region}"
    context = f"-c env_name={shlex.quote(env_name)} -c stage=all"
    lines = [
        f"POOL_ID=$({aws} ssm get-parameter --name /{prefix}/policy_atlas_v3/auth/user_pool_id"
        " --query Parameter.Value --output text)",
        f"{aws} rds modify-db-cluster --db-cluster-identifier {cluster}"
        " --no-deletion-protection --apply-immediately",
    ]
    lines += [
        f"(cd infra && {CDK} destroy {context} --force {prefix}-{stack})" for stack in STACKS
    ]
    lines += [
        f'{aws} cognito-idp update-user-pool --user-pool-id "$POOL_ID"'
        " --deletion-protection INACTIVE",
        f'{aws} cognito-idp delete-user-pool --user-pool-id "$POOL_ID"',
    ]
    lines += [f"{aws} s3 rb s3://{bucket} --force" for bucket in (uploads, documents) if bucket]
    lines += [
        f"for s in $({aws} rds describe-db-cluster-snapshots --db-cluster-identifier {cluster}"
        " --query 'DBClusterSnapshots[].DBClusterSnapshotIdentifier' --output text); do"
        f' {aws} rds delete-db-cluster-snapshot --db-cluster-snapshot-identifier "$s"; done',
    ]
    for group_prefix in (f"/{prefix}/", f"/aws/lambda/{prefix}-"):
        lines.append(
            f"for g in $({aws} logs describe-log-groups --log-group-name-prefix {group_prefix}"
            " --query 'logGroups[].logGroupName' --output text); do"
            f' {aws} logs delete-log-group --log-group-name "$g"; done'
        )
    lines.append(
        f"for p in $({aws} ssm get-parameters-by-path --path /{prefix}/ --recursive"
        " --query 'Parameters[].Name' --output text); do"
        f' {aws} ssm delete-parameter --name "$p"; done'
    )
    return lines


def main(argv: list[str] | None = None) -> int:
    """Print the steps, or run them with ``--apply``."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--env-name", required=True, help="the copy's environment name")
    parser.add_argument("--prefix", default="", help="the copy's name prefix")
    parser.add_argument("--documents-bucket", help="the test-document bucket, if one was made")
    parser.add_argument("--config", type=Path, default=REPO / "infra" / "pa_config.json")
    parser.add_argument("--apply", action="store_true", help="run the steps")
    args = parser.parse_args(argv)
    lines = steps(
        env_name=args.env_name,
        prefix=args.prefix,
        config=json.loads(args.config.read_text(encoding="utf-8")),
        documents_bucket=args.documents_bucket,
    )
    if not args.apply:
        print("\n".join(lines))
        print("\n# nothing was run; add --apply to run these steps", file=sys.stderr)
        return 0
    numbered = (f"echo '+ step {n}'\n{line}" for n, line in enumerate(lines, 1))
    script = "set -euo pipefail\n" + "\n".join(numbered)
    return subprocess.run(["bash", "-c", script], cwd=REPO, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
