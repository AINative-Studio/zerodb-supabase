"""
Tests for zerodb-supabase StorageClient and StorageBucket.

Uses mocked HTTP responses -- no real API calls.

Refs #11353: the real ZeroDB files API is project-scoped, has no bucket
resource, no move/copy, and no server-side path-prefix filter -- these
tests assert against that real shape (upload via the binary
storage/upload route, download via a file_id + presigned download_url,
etc.), not the previous fabricated flat bucket-API shape.
"""

import os
from unittest.mock import MagicMock, patch, call

import pytest

os.environ.setdefault("ZERODB_API_KEY", "test-key-000")
os.environ.setdefault("ZERODB_PROJECT_ID", "test-project-000")

from zerodb_supabase.storage import StorageClient, StorageBucket, StorageFileResponse

FILES_URL = "https://api.ainative.studio/api/v1/projects/test-project/database/files"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_session():
    session = MagicMock()
    session.headers = MagicMock()
    # Make dict() work on headers
    session.headers.__iter__ = MagicMock(return_value=iter([]))
    session.headers.items = MagicMock(return_value=[
        ("Content-Type", "application/json"),
        ("Authorization", "Bearer test-key"),
    ])
    return session


@pytest.fixture
def storage(mock_session):
    return StorageClient(mock_session, FILES_URL)


@pytest.fixture
def bucket(mock_session):
    return StorageBucket(mock_session, FILES_URL, "avatars")


# ---------------------------------------------------------------------------
# StorageFileResponse
# ---------------------------------------------------------------------------

class TestStorageFileResponse:
    def test_response_fields(self):
        r = StorageFileResponse(data={"key": "val"}, path="test/file.txt", status_code=200)
        assert r.data == {"key": "val"}
        assert r.path == "test/file.txt"
        assert r.status_code == 200

    def test_response_repr(self):
        r = StorageFileResponse(path="test.txt")
        assert "test.txt" in repr(r)


# ---------------------------------------------------------------------------
# StorageBucket
# ---------------------------------------------------------------------------

class TestStorageBucket:
    def test_file_path_prefixed(self, bucket):
        assert bucket._file_path("photo.png") == "avatars/photo.png"

    def test_upload_uses_storage_upload_route(self, bucket, mock_session):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "success": True, "file_id": "f1", "file_key": "avatars/photo.png",
        }
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        result = bucket.upload("photo.png", b"fake-image-data")
        assert result.path == "avatars/photo.png"
        assert result.status_code == 200

        url = mock_session.post.call_args[0][0]
        assert url == (
            "https://api.ainative.studio/api/v1/projects/test-project/"
            "database/storage/upload"
        )
        kwargs = mock_session.post.call_args[1]
        assert kwargs["data"]["bucket"] == "avatars"
        assert kwargs["data"]["key"] == "avatars/photo.png"

    @patch("zerodb_supabase.storage._requests.get")
    def test_download_resolves_file_id_then_fetches_download_url(
        self, mock_requests_get, bucket, mock_session
    ):
        # First GET: list page used to find the file by file_key
        list_resp = MagicMock()
        list_resp.json.return_value = [
            {"file_id": "f1", "file_key": "avatars/photo.png"},
        ]
        list_resp.raise_for_status = MagicMock()

        # Second GET: the download route returning a presigned download_url
        download_meta_resp = MagicMock()
        download_meta_resp.json.return_value = {"download_url": "https://cdn.test/f1"}
        download_meta_resp.raise_for_status = MagicMock()

        mock_session.get.side_effect = [list_resp, download_meta_resp]

        # Fetching the presigned URL itself goes through the module-level
        # `requests`, not the authenticated session.
        content_resp = MagicMock()
        content_resp.content = b"file-content"
        content_resp.raise_for_status = MagicMock()
        mock_requests_get.return_value = content_resp

        data = bucket.download("photo.png")
        assert data == b"file-content"

        first_get_url = mock_session.get.call_args_list[0].args[0]
        assert first_get_url == FILES_URL
        second_get_url = mock_session.get.call_args_list[1].args[0]
        assert second_get_url == f"{FILES_URL}/f1/download"
        mock_requests_get.assert_called_once_with("https://cdn.test/f1")

    def test_download_missing_file_raises(self, bucket, mock_session):
        list_resp = MagicMock()
        list_resp.json.return_value = []
        list_resp.raise_for_status = MagicMock()
        mock_session.get.return_value = list_resp

        with pytest.raises(FileNotFoundError):
            bucket.download("missing.png")

    def test_get_public_url_uses_presigned_url_route(self, bucket, mock_session):
        list_resp = MagicMock()
        list_resp.json.return_value = [{"file_id": "f1", "file_key": "avatars/photo.png"}]
        list_resp.raise_for_status = MagicMock()
        mock_session.get.return_value = list_resp

        presign_resp = MagicMock()
        presign_resp.json.return_value = {"url": "https://cdn.test/avatars/photo.png"}
        presign_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = presign_resp

        url = bucket.get_public_url("photo.png")
        assert url == "https://cdn.test/avatars/photo.png"

        post_url = mock_session.post.call_args[0][0]
        assert post_url == f"{FILES_URL}/f1/presigned-url"

    def test_create_signed_url(self, bucket, mock_session):
        list_resp = MagicMock()
        list_resp.json.return_value = [{"file_id": "f1", "file_key": "avatars/photo.png"}]
        list_resp.raise_for_status = MagicMock()
        mock_session.get.return_value = list_resp

        presign_resp = MagicMock()
        presign_resp.json.return_value = {"url": "https://cdn.test/signed/avatars/photo.png"}
        presign_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = presign_resp

        result = bucket.create_signed_url("photo.png", expires_in=7200)
        assert "signedURL" in result
        body = mock_session.post.call_args[1]["json"]
        assert body["expiration"] == 7200

    def test_remove_deletes_each_file_by_id(self, bucket, mock_session):
        list_resp = MagicMock()
        list_resp.json.return_value = [
            {"file_id": "f1", "file_key": "avatars/photo1.png"},
            {"file_id": "f2", "file_key": "avatars/photo2.png"},
        ]
        list_resp.raise_for_status = MagicMock()
        mock_session.get.return_value = list_resp

        delete_resp = MagicMock()
        delete_resp.json.return_value = {"success": True}
        delete_resp.raise_for_status = MagicMock()
        mock_session.request.return_value = delete_resp

        results = bucket.remove(["photo1.png", "photo2.png"])
        assert len(results) == 2
        urls_deleted = [c.args[1] for c in mock_session.request.call_args_list]
        assert f"{FILES_URL}/f1" in urls_deleted
        assert f"{FILES_URL}/f2" in urls_deleted

    def test_list_filters_by_prefix_client_side(self, bucket, mock_session):
        mock_resp = MagicMock()
        mock_resp.json.return_value = [
            {"file_key": "avatars/photo.png"},
            {"file_key": "uploads/other.png"},
        ]
        mock_resp.raise_for_status = MagicMock()
        mock_session.get.return_value = mock_resp

        files = bucket.list()
        assert len(files) == 1
        assert files[0]["file_key"] == "avatars/photo.png"

        url = mock_session.get.call_args[0][0]
        assert url == FILES_URL

    def test_move_raises_not_implemented(self, bucket, mock_session):
        with pytest.raises(NotImplementedError, match="move"):
            bucket.move("old.png", "new.png")
        mock_session.post.assert_not_called()

    def test_copy_raises_not_implemented(self, bucket, mock_session):
        with pytest.raises(NotImplementedError, match="copy"):
            bucket.copy("original.png", "backup.png")
        mock_session.post.assert_not_called()


# ---------------------------------------------------------------------------
# StorageClient
# ---------------------------------------------------------------------------

class TestStorageClient:
    def test_from_returns_bucket(self, storage):
        bucket = storage.from_("uploads")
        assert isinstance(bucket, StorageBucket)

    def test_list_buckets_raises_not_implemented(self, storage, mock_session):
        """Refs #11353: the real files API has no bucket resource."""
        with pytest.raises(NotImplementedError, match="bucket"):
            storage.list_buckets()
        mock_session.get.assert_not_called()

    def test_create_bucket_raises_not_implemented(self, storage, mock_session):
        with pytest.raises(NotImplementedError, match="bucket"):
            storage.create_bucket("new-bucket")
        mock_session.post.assert_not_called()

    def test_delete_bucket_raises_not_implemented(self, storage, mock_session):
        with pytest.raises(NotImplementedError, match="bucket"):
            storage.delete_bucket("old-bucket")
        mock_session.delete.assert_not_called()

    def test_empty_bucket_raises_not_implemented(self, storage, mock_session):
        with pytest.raises(NotImplementedError, match="bucket"):
            storage.empty_bucket("some-bucket")
        mock_session.post.assert_not_called()
