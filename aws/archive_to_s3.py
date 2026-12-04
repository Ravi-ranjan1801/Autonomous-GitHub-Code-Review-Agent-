import argparse
import logging
import os
import sys
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger("archive_to_s3")


def archive_directory(source: Path, bucket: str, prefix: str, region: str | None = None) -> int:
    """Upload files under source to S3, retaining their relative paths."""
    if not source.is_dir():
        raise ValueError(f"Archive source is not a directory: {source}")

    client = boto3.client("s3", region_name=region)
    normalized_prefix = prefix.strip("/")
    uploaded = 0
    for path in sorted(file for file in source.rglob("*") if file.is_file()):
        relative_path = path.relative_to(source).as_posix()
        key = f"{normalized_prefix}/{relative_path}" if normalized_prefix else relative_path
        client.upload_file(
            str(path),
            bucket,
            key,
            ExtraArgs={"ServerSideEncryption": "AES256"},
        )
        logger.info("Archived %s to s3://%s/%s", path, bucket, key)
        uploaded += 1
    return uploaded


def main() -> int:
    parser = argparse.ArgumentParser(description="Archive a directory to an S3 bucket.")
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument("--bucket", default=os.environ.get("S3_ARCHIVE_BUCKET"))
    parser.add_argument("--prefix", default="pr-review")
    parser.add_argument("--region", default=os.environ.get("AWS_DEFAULT_REGION"))
    args = parser.parse_args()

    if not args.bucket:
        parser.error("--bucket or S3_ARCHIVE_BUCKET is required")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    try:
        count = archive_directory(args.source_dir, args.bucket, args.prefix, args.region)
    except (BotoCoreError, ClientError, OSError, ValueError):
        logger.exception("S3 archive failed")
        return 1

    logger.info("Archived %d files to s3://%s/%s", count, args.bucket, args.prefix.strip("/"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
