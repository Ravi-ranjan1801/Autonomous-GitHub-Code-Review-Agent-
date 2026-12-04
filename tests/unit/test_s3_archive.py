from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from aws.archive_to_s3 import archive_directory


@patch("aws.archive_to_s3.boto3.client")
def test_archive_directory_uploads_relative_keys_with_encryption(
    mock_client_factory: MagicMock, tmp_path: Path
) -> None:
    source = tmp_path / "archive"
    nested = source / "logs"
    nested.mkdir(parents=True)
    (nested / "webhook.log").write_text("log data", encoding="utf-8")
    (source / "review.json").write_text("{}", encoding="utf-8")
    s3 = mock_client_factory.return_value

    count = archive_directory(source, "archive-bucket", "pr-review/run-1", "us-east-1")

    assert count == 2
    mock_client_factory.assert_called_once_with("s3", region_name="us-east-1")
    assert [call.args[2] for call in s3.upload_file.call_args_list] == [
        "pr-review/run-1/logs/webhook.log",
        "pr-review/run-1/review.json",
    ]
    assert all(call.kwargs["ExtraArgs"] == {"ServerSideEncryption": "AES256"} for call in s3.upload_file.call_args_list)


def test_archive_directory_rejects_missing_source(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not a directory"):
        archive_directory(tmp_path / "missing", "archive-bucket", "pr-review")
