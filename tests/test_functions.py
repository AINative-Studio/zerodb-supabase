"""
Tests for zerodb-supabase FunctionsClient.

Uses mocked HTTP responses -- no real API calls.

Refs #11353: the real ZeroDB hooks API is flat (/api/v1/hooks, by design --
Refs #11345/#11346), UUID-keyed (not name-keyed), and cannot deploy
arbitrary function code (only register a hook against an existing
first-party handler). These tests assert against that real shape.
"""

import os
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("ZERODB_API_KEY", "test-key-000")
os.environ.setdefault("ZERODB_PROJECT_ID", "test-project-000")

from zerodb_supabase.functions import FunctionsClient, FunctionResponse

HOOKS_URL = "https://api.ainative.studio/api/v1/hooks"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_session():
    return MagicMock()


@pytest.fixture
def functions(mock_session):
    return FunctionsClient(mock_session, HOOKS_URL)


def _list_resp(hooks):
    resp = MagicMock()
    resp.json.return_value = hooks
    resp.raise_for_status = MagicMock()
    return resp


# ---------------------------------------------------------------------------
# FunctionResponse
# ---------------------------------------------------------------------------

class TestFunctionResponse:
    def test_response_fields(self):
        r = FunctionResponse(data={"result": "ok"}, status_code=200)
        assert r.data == {"result": "ok"}
        assert r.status_code == 200

    def test_response_repr(self):
        r = FunctionResponse(data={"x": 1})
        assert "FunctionResponse" in repr(r)


# ---------------------------------------------------------------------------
# invoke()
# ---------------------------------------------------------------------------

class TestInvoke:
    def test_invoke_resolves_hook_id_then_posts_invoke(self, functions, mock_session):
        mock_session.get.return_value = _list_resp(
            [{"id": "hook-1", "hook_name": "process-upload"}]
        )
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"status": "success"}
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        result = functions.invoke("process-upload", {"body": {"file_id": "123"}})
        assert result.data == {"status": "success"}
        assert result.status_code == 200

        url = mock_session.post.call_args[0][0]
        assert url == f"{HOOKS_URL}/hook-1/invoke"
        assert "/api/v1/public/" not in url
        body = mock_session.post.call_args[1]["json"]
        assert body == {"payload": {"file_id": "123"}}

    def test_invoke_unknown_function_raises(self, functions, mock_session):
        mock_session.get.return_value = _list_resp([])

        with pytest.raises(ValueError, match="No hook found"):
            functions.invoke("nonexistent", {"body": {}})
        mock_session.post.assert_not_called()

    def test_invoke_no_options(self, functions, mock_session):
        mock_session.get.return_value = _list_resp(
            [{"id": "hook-1", "hook_name": "my-func"}]
        )
        mock_resp = MagicMock()
        mock_resp.json.return_value = {}
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        result = functions.invoke("my-func")
        assert result.status_code == 200
        body = mock_session.post.call_args[1]["json"]
        assert body == {"payload": {}}

    def test_invoke_text_response(self, functions, mock_session):
        mock_session.get.return_value = _list_resp(
            [{"id": "hook-1", "hook_name": "my-func"}]
        )
        mock_resp = MagicMock()
        mock_resp.json.side_effect = ValueError("not json")
        mock_resp.text = "plain text result"
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        result = functions.invoke("my-func")
        assert result.data == "plain text result"


# ---------------------------------------------------------------------------
# list / get / create / delete
# ---------------------------------------------------------------------------

class TestFunctionManagement:
    def test_list_uses_flat_hooks_url(self, functions, mock_session):
        mock_session.get.return_value = _list_resp(
            [{"hook_name": "func1"}, {"hook_name": "func2"}]
        )

        result = functions.list()
        assert len(result) == 2
        url = mock_session.get.call_args[0][0]
        assert url == HOOKS_URL
        assert "/api/v1/public/" not in url

    def test_get_resolves_by_name_then_fetches_by_id(self, functions, mock_session):
        mock_session.get.side_effect = [
            _list_resp([{"id": "hook-1", "hook_name": "func1"}]),
            _list_resp({"id": "hook-1", "hook_name": "func1", "is_active": True}),
        ]

        result = functions.get("func1")
        assert result["hook_name"] == "func1"
        second_url = mock_session.get.call_args_list[1].args[0]
        assert second_url == f"{HOOKS_URL}/hook-1"

    def test_get_unknown_function_raises(self, functions, mock_session):
        mock_session.get.return_value = _list_resp([])
        with pytest.raises(ValueError, match="No hook found"):
            functions.get("nonexistent")

    def test_create_raises_not_implemented(self, functions, mock_session):
        """Refs #11353: the real hooks API only registers against an
        existing first-party handler, it cannot deploy arbitrary code."""
        with pytest.raises(NotImplementedError, match="create"):
            functions.create("new-func", {"runtime": "python3.12"})
        mock_session.post.assert_not_called()

    def test_delete_resolves_by_name_then_deletes_by_id(self, functions, mock_session):
        mock_session.get.return_value = _list_resp(
            [{"id": "hook-1", "hook_name": "old-func"}]
        )
        delete_resp = MagicMock()
        delete_resp.json.side_effect = ValueError("no content")
        delete_resp.raise_for_status = MagicMock()
        mock_session.request.return_value = delete_resp

        result = functions.delete("old-func")
        assert result == {"deleted": True}

        args = mock_session.request.call_args[0]
        assert args[0] == "DELETE"
        assert args[1] == f"{HOOKS_URL}/hook-1"

    def test_delete_unknown_function_raises(self, functions, mock_session):
        mock_session.get.return_value = _list_resp([])
        with pytest.raises(ValueError, match="No hook found"):
            functions.delete("nonexistent")
        mock_session.request.assert_not_called()
