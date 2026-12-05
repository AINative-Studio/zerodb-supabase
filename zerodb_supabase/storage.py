"""
StorageClient -- Supabase Storage-compatible interface backed by ZeroDB files API.

    client.storage.from_('avatars').upload('avatar.png', file_data)
    url = client.storage.from_('avatars').get_public_url('avatar.png')
    client.storage.from_('avatars').download('avatar.png')

Maps onto the real, project-scoped ZeroDB files API (Refs #11353):
  - upload   -> POST .../database/storage/upload  (multipart: file, bucket, key, metadata)
  - download -> GET  .../database/files (list+match by file_key) then
                GET  .../database/files/{file_id}/download (returns a download_url,
                NOT raw bytes -- this client then fetches that URL itself)
  - get_public_url / create_signed_url
             -> POST .../database/files/{file_id}/presigned-url
  - remove   -> DELETE .../database/files/{file_id}
  - list     -> GET  .../database/files (no server-side path-prefix filter --
                Refs #11353: this client filters client-side after fetching)

There is NO bucket concept, NO move/copy, and NO server-side prefix/path
filtering on the real API -- `list_buckets`/`get_bucket`/`create_bucket`/
`delete_bucket`/`empty_bucket`/`move`/`copy` below raise NotImplementedError
rather than silently returning wrong data for a feature that does not exist
server-side.
"""

import requests as _requests


class StorageFileResponse:
    """Response wrapper for storage operations."""

    def __init__(self, data=None, path=None, status_code=200):
        self.data = data
        self.path = path
        self.status_code = status_code

    def __repr__(self):
        return f"StorageFileResponse(path={self.path!r})"


class StorageBucket:
    """Supabase StorageBucket-compatible interface for a single bucket.

    Maps to ZeroDB files API with bucket prefix as directory.
    """

    def __init__(self, session, files_url, bucket_name):
        self._session = session
        # files_url is already project-scoped, e.g.
        # ".../api/v1/projects/{project_id}/database/files" -- Refs #11353.
        self._files_url = files_url
        self._bucket = bucket_name

    def _file_path(self, path):
        """Build full file path with bucket prefix."""
        return f"{self._bucket}/{path}"

    def upload(self, path, file_data, file_options=None):
        """Upload a file to the bucket via the real binary upload route
        (POST .../database/storage/upload) -- Refs #11353.

        Args:
            path: File path within the bucket.
            file_data: File content (bytes or file-like object).
            file_options: Optional dict with content_type, cache_control, etc.

        Returns:
            StorageFileResponse with upload result.
        """
        full_path = self._file_path(path)
        content_type = "application/octet-stream"
        if file_options and "content_type" in file_options:
            content_type = file_options["content_type"]
        elif file_options and "contentType" in file_options:
            content_type = file_options["contentType"]

        files = {"file": (path, file_data, content_type)}
        data = {"bucket": self._bucket, "key": full_path}

        # Temporarily remove JSON content-type for multipart
        headers = dict(self._session.headers)
        headers.pop("Content-Type", None)

        # storage/upload hangs off .../database, same base as .../database/files
        storage_upload_url = self._files_url.rsplit("/files", 1)[0] + "/storage/upload"
        resp = self._session.post(
            storage_upload_url,
            files=files,
            data=data,
            headers=headers,
        )
        resp.raise_for_status()
        result = resp.json()

        return StorageFileResponse(
            data=result,
            path=full_path,
            status_code=resp.status_code,
        )

    def _find_file_by_key(self, full_path):
        """Look up a file's metadata by its stored key.

        The real files API has no server-side filter-by-key (Refs #11353)
        -- this pages through GET .../database/files and matches
        client-side. O(n) in the number of files in the project; fine for
        the common case, but not a server-side index lookup.
        """
        skip = 0
        limit = 100
        while True:
            resp = self._session.get(
                self._files_url, params={"skip": skip, "limit": limit}
            )
            resp.raise_for_status()
            page = resp.json()
            if not page:
                return None
            for f in page:
                if f.get("file_key") == full_path:
                    return f
            if len(page) < limit:
                return None
            skip += limit

    def download(self, path):
        """Download a file from the bucket.

        The real download route (GET .../files/{file_id}/download) returns
        a presigned `download_url`, not raw bytes -- this fetches that URL
        itself to preserve the Supabase client's bytes-returning contract
        (Refs #11353).

        Args:
            path: File path within the bucket.

        Returns:
            bytes -- file content.
        """
        full_path = self._file_path(path)
        meta = self._find_file_by_key(full_path)
        if meta is None:
            raise FileNotFoundError(f"No file found for path '{full_path}'")

        resp = self._session.get(f"{self._files_url}/{meta['file_id']}/download")
        resp.raise_for_status()
        result = resp.json()
        download_url = result.get("download_url")
        if not download_url:
            raise RuntimeError(f"No download_url returned for '{full_path}'")

        content_resp = _requests.get(download_url)
        content_resp.raise_for_status()
        return content_resp.content

    def get_public_url(self, path):
        """Get a (presigned) URL for a file via
        POST .../files/{file_id}/presigned-url -- Refs #11353.

        Args:
            path: File path within the bucket.

        Returns:
            str -- presigned URL.
        """
        full_path = self._file_path(path)
        meta = self._find_file_by_key(full_path)
        if meta is None:
            raise FileNotFoundError(f"No file found for path '{full_path}'")

        resp = self._session.post(
            f"{self._files_url}/{meta['file_id']}/presigned-url",
            json={"operation": "download"},
        )
        resp.raise_for_status()
        result = resp.json()
        return result.get("url", result.get("presigned_url", ""))

    def create_signed_url(self, path, expires_in=3600):
        """Create a signed URL for temporary access via
        POST .../files/{file_id}/presigned-url -- Refs #11353.

        Args:
            path: File path within the bucket.
            expires_in: Seconds until expiration (default 1 hour).

        Returns:
            dict with signedURL.
        """
        full_path = self._file_path(path)
        meta = self._find_file_by_key(full_path)
        if meta is None:
            raise FileNotFoundError(f"No file found for path '{full_path}'")

        resp = self._session.post(
            f"{self._files_url}/{meta['file_id']}/presigned-url",
            json={"operation": "download", "expiration": expires_in},
        )
        resp.raise_for_status()
        result = resp.json()
        return {"signedURL": result.get("url", result.get("presigned_url", ""))}

    def remove(self, paths):
        """Remove file(s) from the bucket via DELETE .../files/{file_id}
        (one request per file -- the real API has no bulk file delete,
        Refs #11353).

        Args:
            paths: List of file paths to remove.

        Returns:
            list of per-file deletion result dicts.
        """
        results = []
        for p in paths:
            full_path = self._file_path(p)
            meta = self._find_file_by_key(full_path)
            if meta is None:
                continue
            resp = self._session.request(
                "DELETE", f"{self._files_url}/{meta['file_id']}"
            )
            resp.raise_for_status()
            results.append(resp.json())
        return results

    def list(self, path="", limit=100, offset=0, sort_by=None):
        """List files in the bucket.

        The real files API has no server-side path-prefix filter
        (Refs #11353) -- this fetches a page from GET .../database/files
        and filters by the bucket/path prefix client-side, so `limit`/
        `offset` here apply to the UNFILTERED underlying page, not the
        filtered result count.

        Args:
            path: Directory path prefix.
            limit: Max results to fetch from the underlying page.
            offset: Pagination offset (`skip`) into the underlying page.
            sort_by: Unsupported -- the real API has no sort parameter for
                file listing; accepted for signature compatibility only.

        Returns:
            list of file metadata dicts whose file_key matches the prefix.
        """
        prefix = self._file_path(path) if path else f"{self._bucket}/"
        resp = self._session.get(
            self._files_url, params={"skip": offset, "limit": limit}
        )
        resp.raise_for_status()
        result = resp.json()
        files = result if isinstance(result, list) else result.get("files", [])
        return [f for f in files if f.get("file_key", "").startswith(prefix)]

    def move(self, from_path, to_path):
        """Move/rename a file within the bucket.

        No real equivalent exists: the files API has no move/rename route
        (Refs #11353).
        """
        raise NotImplementedError(
            "zerodb-supabase: move() has no equivalent on the real ZeroDB "
            "files API -- download the file and re-upload at the new path, "
            "then remove() the old one."
        )

    def copy(self, from_path, to_path):
        """Copy a file within the bucket.

        No real equivalent exists: the files API has no copy route
        (Refs #11353).
        """
        raise NotImplementedError(
            "zerodb-supabase: copy() has no equivalent on the real ZeroDB "
            "files API -- download the file and re-upload it at the new "
            "path."
        )


class StorageClient:
    """Supabase StorageClient-compatible interface.

    Usage:
        client.storage.from_('bucket-name').upload(...)
    """

    def __init__(self, session, files_url):
        self._session = session
        self._files_url = files_url

    def from_(self, bucket_name):
        """Get a StorageBucket instance for the named bucket.

        Args:
            bucket_name: Name of the storage bucket.

        Returns:
            StorageBucket instance.
        """
        return StorageBucket(self._session, self._files_url, bucket_name)

    # Bucket management (Refs #11353): the real ZeroDB files API has no
    # bucket concept at all -- "buckets" here are purely a path-prefix
    # convention this client applies to file_key, with no server-side
    # bucket resource to list/create/delete/empty. Rather than call a
    # route that 404s (or silently no-op), these raise clearly so callers
    # port their bucket-management code to a different scheme.

    def list_buckets(self):
        """No real equivalent -- the files API has no bucket resource."""
        raise NotImplementedError(
            "zerodb-supabase: list_buckets() has no equivalent on the real "
            "ZeroDB files API -- there is no bucket resource server-side "
            "(Refs #11353). Use storage.from_(name).list() per bucket "
            "prefix instead."
        )

    def get_bucket(self, bucket_id):
        """No real equivalent -- the files API has no bucket resource."""
        raise NotImplementedError(
            "zerodb-supabase: get_bucket() has no equivalent on the real "
            "ZeroDB files API -- there is no bucket resource server-side "
            "(Refs #11353)."
        )

    def create_bucket(self, bucket_id, options=None):
        """No real equivalent -- buckets are just a path prefix here; no
        server-side creation step is needed or possible."""
        raise NotImplementedError(
            "zerodb-supabase: create_bucket() has no equivalent on the "
            "real ZeroDB files API -- there is no bucket resource to "
            "create (Refs #11353). storage.from_(name) works immediately "
            "without a create step."
        )

    def delete_bucket(self, bucket_id):
        """No real equivalent -- the files API has no bucket resource."""
        raise NotImplementedError(
            "zerodb-supabase: delete_bucket() has no equivalent on the "
            "real ZeroDB files API (Refs #11353). Use "
            "storage.from_(name).remove([...]) to delete its files "
            "individually."
        )

    def empty_bucket(self, bucket_id):
        """No real equivalent -- the files API has no bucket resource."""
        raise NotImplementedError(
            "zerodb-supabase: empty_bucket() has no equivalent on the "
            "real ZeroDB files API (Refs #11353). Use "
            "storage.from_(name).list() + .remove([...]) instead."
        )
