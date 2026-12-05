"""
QueryBuilder -- Supabase-compatible query builder for ZeroDB tables.

Supports the Supabase chaining pattern:

    client.table('users').select('*').eq('active', True).limit(10).execute()

Maps onto the real, project-scoped ZeroDB tables API (Refs #11353):
  - select -> POST .../tables/{table}/query   (MongoDB-style `filter`)
  - insert -> POST .../tables/{table}/rows            (single row, `row_data`)
            / POST .../tables/{table}/rows/batch       (multiple rows)
  - update -> PUT  .../tables/{table}/rows/bulk  ({"filter", "update": {"$set": ...}})
  - delete -> DELETE .../tables/{table}/rows/bulk  ({"filter": ...})

There is no generic /insert, /update, /upsert, /delete, /query dispatcher on
the real API (unlike the previous code's assumption) -- each verb has its
own resource-specific route. There is also no upsert for table rows at all
(only for vectors) -- `upsert()` here degrades to insert-only and raises if
the caller relies on update-on-conflict semantics; see `_execute_upsert`.
"""

# PostgREST-style filter operator -> MongoDB-style operator the real
# /database/tables/{table}/query and rows/bulk routes understand
# (MongoFilterTranslator supports $eq, $ne, $gt, $gte, $lt, $lte, $in, $nin,
# $contains, $icontains, $ieq, $regex -- Refs #11353).
_OP_MAP = {
    "eq": "$eq",
    "neq": "$ne",
    "gt": "$gt",
    "gte": "$gte",
    "lt": "$lt",
    "lte": "$lte",
    "like": "$contains",
    "ilike": "$icontains",
    "in": "$in",
}


def _translate_filters(filters):
    """Translate a list of PostgREST-style filter dicts
    ({"column": ..., "op": ..., "value": ...}) into a single MongoDB-style
    `filter` dict the real tables API understands.

    `is_`/`not_`/`contains`/`contained_by`/`or_` have no real equivalent on
    this API (no IS-null-check operator distinct from $eq, no negation
    wrapper, no array containment, no OR) and are dropped with a
    ValueError rather than silently mistranslated -- callers relying on
    those need a different query strategy (Refs #11353).
    """
    result = {}
    for f in filters:
        op = f.get("op")
        if op not in _OP_MAP:
            raise ValueError(
                f"zerodb-supabase: filter operator '{op}' has no equivalent "
                "on the real ZeroDB tables API (Refs #11353) -- supported: "
                f"{sorted(_OP_MAP)}"
            )
        column = f["column"]
        mongo_op = _OP_MAP[op]
        result.setdefault(column, {})[mongo_op] = f["value"]
    return result


class APIResponse:
    """Response wrapper matching Supabase APIResponse."""

    def __init__(self, data, count=None, status_code=200):
        self.data = data
        self.count = count
        self.status_code = status_code

    def __repr__(self):
        return f"APIResponse(data={self.data!r}, count={self.count})"


class QueryBuilder:
    """Chainable query builder that maps Supabase query API to ZeroDB.

    Usage:
        qb = QueryBuilder(session, base_url, 'users')
        result = qb.select('*').eq('active', True).execute()
    """

    def __init__(self, session, tables_url, table_name):
        self._session = session
        # tables_url is already project-scoped, e.g.
        # ".../api/v1/projects/{project_id}/database/tables" -- Refs #11353.
        self._tables_url = tables_url
        self._table = table_name
        self._table_url = f"{tables_url}/{table_name}"
        self._operation = None  # 'select', 'insert', 'update', 'upsert', 'delete'
        self._columns = "*"
        self._filters = []
        self._order_col = None
        self._order_asc = True
        self._limit_val = None
        self._offset_val = None
        self._data = None
        self._count_mode = None
        self._single = False

    # ------------------------------------------------------------------
    # Operations
    # ------------------------------------------------------------------

    def select(self, columns="*", count=None):
        """Select columns from the table.

        Args:
            columns: Column names (comma-separated string or '*').
            count: Count mode ('exact', 'planned', 'estimated') or None.

        Returns:
            self for chaining.
        """
        self._operation = "select"
        self._columns = columns
        self._count_mode = count
        return self

    def insert(self, data, count=None):
        """Insert row(s) into the table.

        Args:
            data: Dict (single row) or list of dicts (multiple rows).
            count: Count mode or None.

        Returns:
            self for chaining.
        """
        self._operation = "insert"
        self._data = data if isinstance(data, list) else [data]
        self._count_mode = count
        return self

    def update(self, data, count=None):
        """Update rows matching filters.

        Args:
            data: Dict of columns to update.
            count: Count mode or None.

        Returns:
            self for chaining.
        """
        self._operation = "update"
        self._data = data
        self._count_mode = count
        return self

    def upsert(self, data, count=None):
        """Insert or update row(s).

        Args:
            data: Dict or list of dicts.
            count: Count mode or None.

        Returns:
            self for chaining.
        """
        self._operation = "upsert"
        self._data = data if isinstance(data, list) else [data]
        self._count_mode = count
        return self

    def delete(self, count=None):
        """Delete rows matching filters.

        Args:
            count: Count mode or None.

        Returns:
            self for chaining.
        """
        self._operation = "delete"
        self._count_mode = count
        return self

    # ------------------------------------------------------------------
    # Filters (PostgREST-compatible)
    # ------------------------------------------------------------------

    def eq(self, column, value):
        """Equal to."""
        self._filters.append({"column": column, "op": "eq", "value": value})
        return self

    def neq(self, column, value):
        """Not equal to."""
        self._filters.append({"column": column, "op": "neq", "value": value})
        return self

    def gt(self, column, value):
        """Greater than."""
        self._filters.append({"column": column, "op": "gt", "value": value})
        return self

    def gte(self, column, value):
        """Greater than or equal to."""
        self._filters.append({"column": column, "op": "gte", "value": value})
        return self

    def lt(self, column, value):
        """Less than."""
        self._filters.append({"column": column, "op": "lt", "value": value})
        return self

    def lte(self, column, value):
        """Less than or equal to."""
        self._filters.append({"column": column, "op": "lte", "value": value})
        return self

    def like(self, column, pattern):
        """LIKE pattern match."""
        self._filters.append({"column": column, "op": "like", "value": pattern})
        return self

    def ilike(self, column, pattern):
        """Case-insensitive LIKE pattern match."""
        self._filters.append({"column": column, "op": "ilike", "value": pattern})
        return self

    def is_(self, column, value):
        """IS check (for null/true/false)."""
        self._filters.append({"column": column, "op": "is", "value": value})
        return self

    def in_(self, column, values):
        """IN check (value in list)."""
        self._filters.append({"column": column, "op": "in", "value": values})
        return self

    def contains(self, column, value):
        """Contains (for arrays/JSON)."""
        self._filters.append({"column": column, "op": "cs", "value": value})
        return self

    def contained_by(self, column, value):
        """Contained by (for arrays/JSON)."""
        self._filters.append({"column": column, "op": "cd", "value": value})
        return self

    def not_(self, column, op, value):
        """Negate a filter."""
        self._filters.append({"column": column, "op": f"not.{op}", "value": value})
        return self

    def or_(self, *filters):
        """OR filter (comma-separated PostgREST conditions)."""
        self._filters.append({"op": "or", "value": filters})
        return self

    def filter(self, column, op, value):
        """Generic filter."""
        self._filters.append({"column": column, "op": op, "value": value})
        return self

    # ------------------------------------------------------------------
    # Modifiers
    # ------------------------------------------------------------------

    def order(self, column, desc=False):
        """Order results by column.

        Args:
            column: Column name.
            desc: If True, order descending.

        Returns:
            self for chaining.
        """
        self._order_col = column
        self._order_asc = not desc
        return self

    def limit(self, count):
        """Limit number of results.

        Args:
            count: Maximum number of rows.

        Returns:
            self for chaining.
        """
        self._limit_val = count
        return self

    def offset(self, count):
        """Skip first N results (for pagination).

        Args:
            count: Number of rows to skip.

        Returns:
            self for chaining.
        """
        self._offset_val = count
        return self

    def range(self, start, end):
        """Limit to a range of rows.

        Args:
            start: Start index.
            end: End index (inclusive).

        Returns:
            self for chaining.
        """
        self._offset_val = start
        self._limit_val = end - start + 1
        return self

    def single(self):
        """Return a single row instead of a list.

        Returns:
            self for chaining.
        """
        self._single = True
        self._limit_val = 1
        return self

    def maybe_single(self):
        """Return a single row or None.

        Returns:
            self for chaining.
        """
        self._single = True
        self._limit_val = 1
        return self

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    @staticmethod
    def _unwrap_row(row):
        """The real row schema nests stored fields under `row_data` --
        {"row_id": ..., "row_data": {...the fields callers want...}}. Fall
        back to a flat shape for backward/mocked-response compatibility
        (Refs #11353)."""
        return row.get("row_data", row) if isinstance(row, dict) else row

    def _build_query_body(self):
        """Build the request body for the real
        .../tables/{table}/query route (MongoQueryRequest -- Refs #11353)."""
        body = {}

        if self._filters:
            body["filter"] = _translate_filters(self._filters)

        if self._order_col:
            body["sort"] = {self._order_col: 1 if self._order_asc else -1}

        if self._limit_val is not None:
            body["limit"] = self._limit_val

        if self._offset_val is not None:
            body["skip"] = self._offset_val

        return body

    def execute(self):
        """Execute the query and return an APIResponse.

        Returns:
            APIResponse with data and optional count.
        """
        if self._operation == "select":
            return self._execute_select()
        elif self._operation == "insert":
            return self._execute_insert()
        elif self._operation == "update":
            return self._execute_update()
        elif self._operation == "upsert":
            return self._execute_upsert()
        elif self._operation == "delete":
            return self._execute_delete()
        else:
            raise ValueError(
                "No operation specified. Call select(), insert(), update(), "
                "upsert(), or delete() before execute()."
            )

    def _execute_select(self):
        """Execute a SELECT via the real .../tables/{table}/query route."""
        body = self._build_query_body()

        resp = self._session.post(f"{self._table_url}/query", json=body)
        resp.raise_for_status()
        result = resp.json()

        raw_rows = result.get("rows", result.get("data", []))
        rows = [self._unwrap_row(r) for r in raw_rows]

        count = result.get("total") if self._count_mode else None

        if self._single:
            rows = rows[0] if rows else None

        return APIResponse(data=rows, count=count, status_code=resp.status_code)

    def _execute_insert(self):
        """Execute an INSERT via the real tables API.

        A single row goes to POST .../rows ({"row_data": {...}}); multiple
        rows go to POST .../rows/batch ({"rows": [{"row_data": {...}}, ...]})
        -- Refs #11353.
        """
        rows = self._data if isinstance(self._data, list) else [self._data]

        if len(rows) == 1:
            resp = self._session.post(
                f"{self._table_url}/rows", json={"row_data": rows[0]}
            )
            resp.raise_for_status()
            result = resp.json()
            inserted = [self._unwrap_row(result)]
        else:
            resp = self._session.post(
                f"{self._table_url}/rows/batch",
                json={"rows": [{"row_data": r} for r in rows]},
            )
            resp.raise_for_status()
            result = resp.json()
            raw = result.get("rows", result.get("data", []))
            inserted = [self._unwrap_row(r) for r in raw] or rows

        return APIResponse(data=inserted, status_code=resp.status_code)

    def _execute_update(self):
        """Execute an UPDATE via the real PUT .../rows/bulk route
        (BulkUpdateRequest: {"filter": ..., "update": {"$set": ...}})."""
        body = {
            "filter": _translate_filters(self._filters) if self._filters else {},
            "update": {"$set": self._data},
        }

        resp = self._session.put(f"{self._table_url}/rows/bulk", json=body)
        resp.raise_for_status()
        result = resp.json()

        return APIResponse(data=result, status_code=resp.status_code)

    def _execute_upsert(self):
        """Supabase upsert = insert-or-update-on-conflict. The real API has
        NO upsert for table rows at all (only for vectors, Refs #11353) --
        there is no server-side conflict target to upsert against. Rather
        than silently behave like a plain insert (which would duplicate
        rows on a repeat call, the opposite of what upsert() promises),
        this raises so callers know to use insert()/update() explicitly."""
        raise NotImplementedError(
            "zerodb-supabase: upsert() has no equivalent on the real ZeroDB "
            "tables API (Refs #11353) -- there is no row-level conflict "
            "target to upsert against. Use insert() for new rows or "
            "update() with an eq() filter for existing ones."
        )

    def _execute_delete(self):
        """Execute a DELETE via the real DELETE .../rows/bulk route
        (BulkDeleteRequest: {"filter": ...})."""
        body = {"filter": _translate_filters(self._filters) if self._filters else {}}

        resp = self._session.request(
            "DELETE", f"{self._table_url}/rows/bulk", json=body
        )
        resp.raise_for_status()
        result = resp.json()

        count = result.get("deleted_count")
        return APIResponse(data=result, count=count, status_code=resp.status_code)
