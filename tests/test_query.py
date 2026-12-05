"""
Tests for zerodb-supabase QueryBuilder.

Uses mocked HTTP responses -- no real API calls.

Refs #11353: the real ZeroDB tables API is project-scoped and has no
generic insert/update/upsert/delete/query dispatcher -- each verb has its
own resource-specific route, and row content is nested under `row_data`.
These tests assert against that real shape, not the previous fabricated
flat-dispatcher shape.
"""

import os
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("ZERODB_API_KEY", "test-key-000")
os.environ.setdefault("ZERODB_PROJECT_ID", "test-project-000")

from zerodb_supabase.query import QueryBuilder, APIResponse


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_session():
    session = MagicMock()
    return session


@pytest.fixture
def qb(mock_session):
    return QueryBuilder(
        mock_session,
        "https://api.ainative.studio/api/v1/projects/test-project/database/tables",
        "users",
    )


# ---------------------------------------------------------------------------
# APIResponse
# ---------------------------------------------------------------------------

class TestAPIResponse:
    def test_response_data(self):
        r = APIResponse(data=[{"id": 1}], count=1, status_code=200)
        assert r.data == [{"id": 1}]
        assert r.count == 1
        assert r.status_code == 200

    def test_response_repr(self):
        r = APIResponse(data=[], count=0)
        assert "APIResponse" in repr(r)


# ---------------------------------------------------------------------------
# SELECT
# ---------------------------------------------------------------------------

class TestSelect:
    def test_select_all_uses_project_scoped_table_query_url(self, qb, mock_session):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": [{"row_id": "r1", "row_data": {"id": 1, "name": "Alice"}}]}
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        result = qb.select("*").execute()
        assert result.data == [{"id": 1, "name": "Alice"}]

        url = mock_session.post.call_args[0][0]
        assert url == (
            "https://api.ainative.studio/api/v1/projects/test-project/"
            "database/tables/users/query"
        )
        assert "/api/v1/public/" not in url

    def test_select_with_eq_filter_translates_to_mongo_style(self, qb, mock_session):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": [{"row_data": {"id": 1}}]}
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        qb.select("*").eq("active", True).execute()
        body = mock_session.post.call_args[1]["json"]
        assert body["filter"] == {"active": {"$eq": True}}

    def test_select_with_multiple_filters(self, qb, mock_session):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": []}
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        qb.select("*").eq("active", True).gt("age", 18).execute()
        body = mock_session.post.call_args[1]["json"]
        assert body["filter"] == {"active": {"$eq": True}, "age": {"$gt": 18}}

    def test_select_with_order(self, qb, mock_session):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": []}
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        qb.select("*").order("created_at", desc=True).execute()
        body = mock_session.post.call_args[1]["json"]
        assert body["sort"] == {"created_at": -1}

    def test_select_with_order_ascending(self, qb, mock_session):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": []}
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        qb.select("*").order("created_at").execute()
        body = mock_session.post.call_args[1]["json"]
        assert body["sort"] == {"created_at": 1}

    def test_select_with_limit(self, qb, mock_session):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": []}
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        qb.select("*").limit(10).execute()
        body = mock_session.post.call_args[1]["json"]
        assert body["limit"] == 10

    def test_select_with_offset_maps_to_skip(self, qb, mock_session):
        """The real MongoQueryRequest field is `skip`, not `offset`."""
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": []}
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        qb.select("*").offset(20).execute()
        body = mock_session.post.call_args[1]["json"]
        assert body["skip"] == 20
        assert "offset" not in body

    def test_select_single(self, qb, mock_session):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": [{"row_data": {"id": 1, "name": "Alice"}}]}
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        result = qb.select("*").eq("id", 1).single().execute()
        assert result.data == {"id": 1, "name": "Alice"}

    def test_select_single_empty(self, qb, mock_session):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": []}
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        result = qb.select("*").eq("id", 999).single().execute()
        assert result.data is None

    def test_select_range_maps_to_skip_and_limit(self, qb, mock_session):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": []}
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        qb.select("*").range(10, 19).execute()
        body = mock_session.post.call_args[1]["json"]
        assert body["skip"] == 10
        assert body["limit"] == 10

    def test_select_flat_row_shape_still_works(self, qb, mock_session):
        """Backward/mocked-response compatibility: a flat row dict (no
        nested row_data) is also handled."""
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": [{"id": 1, "name": "Alice"}]}
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        result = qb.select("*").execute()
        assert result.data == [{"id": 1, "name": "Alice"}]

    def test_unsupported_filter_operator_raises(self, qb, mock_session):
        """`contains`/`contained_by`/`or_`/`is_` have no real equivalent."""
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        with pytest.raises(ValueError, match="no equivalent"):
            qb.select("*").is_("deleted_at", None).execute()


# ---------------------------------------------------------------------------
# INSERT
# ---------------------------------------------------------------------------

class TestInsert:
    def test_insert_single_row_uses_rows_route(self, qb, mock_session):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"row_id": "r1", "row_data": {"id": 1, "name": "Alice"}}
        mock_resp.status_code = 201
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        result = qb.insert({"name": "Alice", "email": "alice@example.com"}).execute()

        url = mock_session.post.call_args[0][0]
        assert url == (
            "https://api.ainative.studio/api/v1/projects/test-project/"
            "database/tables/users/rows"
        )
        body = mock_session.post.call_args[1]["json"]
        assert body["row_data"] == {"name": "Alice", "email": "alice@example.com"}
        assert result.data == [{"id": 1, "name": "Alice"}]

    def test_insert_multiple_rows_uses_batch_route(self, qb, mock_session):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "rows": [
                {"row_id": "r1", "row_data": {"id": 1, "name": "Alice"}},
                {"row_id": "r2", "row_data": {"id": 2, "name": "Bob"}},
            ]
        }
        mock_resp.status_code = 201
        mock_resp.raise_for_status = MagicMock()
        mock_session.post.return_value = mock_resp

        rows = [{"name": "Alice"}, {"name": "Bob"}]
        result = qb.insert(rows).execute()

        url = mock_session.post.call_args[0][0]
        assert url == (
            "https://api.ainative.studio/api/v1/projects/test-project/"
            "database/tables/users/rows/batch"
        )
        body = mock_session.post.call_args[1]["json"]
        assert body["rows"] == [{"row_data": {"name": "Alice"}}, {"row_data": {"name": "Bob"}}]
        assert len(result.data) == 2


# ---------------------------------------------------------------------------
# UPDATE
# ---------------------------------------------------------------------------

class TestUpdate:
    def test_update_with_filter_uses_rows_bulk_put(self, qb, mock_session):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"matched_count": 1, "modified_count": 1}
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.put.return_value = mock_resp

        qb.update({"name": "Alice Updated"}).eq("id", 1).execute()

        url = mock_session.put.call_args[0][0]
        assert url == (
            "https://api.ainative.studio/api/v1/projects/test-project/"
            "database/tables/users/rows/bulk"
        )
        body = mock_session.put.call_args[1]["json"]
        assert body["filter"] == {"id": {"$eq": 1}}
        assert body["update"] == {"$set": {"name": "Alice Updated"}}


# ---------------------------------------------------------------------------
# UPSERT
# ---------------------------------------------------------------------------

class TestUpsert:
    def test_upsert_raises_not_implemented(self, qb, mock_session):
        """Refs #11353: the real tables API has no upsert for rows (only
        for vectors) -- there is no conflict target to upsert against."""
        with pytest.raises(NotImplementedError, match="upsert"):
            qb.upsert({"id": 1, "name": "Alice"}).execute()
        mock_session.post.assert_not_called()


# ---------------------------------------------------------------------------
# DELETE
# ---------------------------------------------------------------------------

class TestDelete:
    def test_delete_with_filter_uses_rows_bulk_delete(self, qb, mock_session):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"deleted_count": 1}
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.request.return_value = mock_resp

        result = qb.delete().eq("id", 1).execute()

        args, kwargs = mock_session.request.call_args
        assert args[0] == "DELETE"
        assert args[1] == (
            "https://api.ainative.studio/api/v1/projects/test-project/"
            "database/tables/users/rows/bulk"
        )
        assert kwargs["json"]["filter"] == {"id": {"$eq": 1}}
        assert result.count == 1


# ---------------------------------------------------------------------------
# Filters (PostgREST-style builder methods -- unchanged)
# ---------------------------------------------------------------------------

class TestFilters:
    def test_neq(self, qb):
        qb.neq("status", "deleted")
        assert qb._filters[-1] == {"column": "status", "op": "neq", "value": "deleted"}

    def test_gt(self, qb):
        qb.gt("age", 18)
        assert qb._filters[-1] == {"column": "age", "op": "gt", "value": 18}

    def test_gte(self, qb):
        qb.gte("score", 90)
        assert qb._filters[-1] == {"column": "score", "op": "gte", "value": 90}

    def test_lt(self, qb):
        qb.lt("price", 100)
        assert qb._filters[-1] == {"column": "price", "op": "lt", "value": 100}

    def test_lte(self, qb):
        qb.lte("count", 5)
        assert qb._filters[-1] == {"column": "count", "op": "lte", "value": 5}

    def test_like(self, qb):
        qb.like("name", "%alice%")
        assert qb._filters[-1] == {"column": "name", "op": "like", "value": "%alice%"}

    def test_ilike(self, qb):
        qb.ilike("name", "%ALICE%")
        assert qb._filters[-1] == {"column": "name", "op": "ilike", "value": "%ALICE%"}

    def test_is_(self, qb):
        qb.is_("deleted_at", None)
        assert qb._filters[-1] == {"column": "deleted_at", "op": "is", "value": None}

    def test_in_(self, qb):
        qb.in_("status", ["active", "pending"])
        assert qb._filters[-1] == {"column": "status", "op": "in", "value": ["active", "pending"]}

    def test_contains(self, qb):
        qb.contains("tags", ["python"])
        assert qb._filters[-1] == {"column": "tags", "op": "cs", "value": ["python"]}

    def test_not_(self, qb):
        qb.not_("status", "eq", "deleted")
        assert qb._filters[-1] == {"column": "status", "op": "not.eq", "value": "deleted"}

    def test_generic_filter(self, qb):
        qb.filter("col", "custom_op", "val")
        assert qb._filters[-1] == {"column": "col", "op": "custom_op", "value": "val"}


# ---------------------------------------------------------------------------
# No operation error
# ---------------------------------------------------------------------------

class TestNoOperation:
    def test_execute_without_operation_raises(self, qb):
        with pytest.raises(ValueError, match="No operation specified"):
            qb.execute()
