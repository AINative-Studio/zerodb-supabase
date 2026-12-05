"""
FunctionsClient -- Supabase Edge Functions-compatible interface backed by ZeroDB hooks API.

    result = client.functions.invoke('process-upload', {'file_id': '123'})

Maps onto the real, flat ZeroDB hooks API (Refs #11353, #11344/#11345/#11346
-- the hooks routes are the one exception to project-scoping here: they are
genuinely flat at /api/v1/hooks, with project_id scoped via the request
body/query, not the URL path):
  - list   -> GET  /api/v1/hooks            (hook_name is a client-side filter
              below -- the real list route has no filter-by-name param)
  - get    -> resolved via list() + match on hook_name, then
              GET  /api/v1/hooks/{hook_id}  (the real route is UUID-keyed,
              not name-keyed)
  - invoke -> resolved the same way, then POST /api/v1/hooks/{hook_id}/invoke
  - delete -> resolved the same way, then DELETE /api/v1/hooks/{hook_id}

`create()` has no equivalent: the real hooks API only registers a hook
pointing at an existing first-party handler (HookCreate.hook_name must match
a handler ZeroDB already ships) -- it cannot deploy arbitrary function code,
unlike Supabase Edge Functions. It raises NotImplementedError rather than
silently registering something that will 422 on first invoke.
"""


class FunctionResponse:
    """Response wrapper for function invocations."""

    def __init__(self, data=None, status_code=200):
        self.data = data
        self.status_code = status_code

    def __repr__(self):
        return f"FunctionResponse(data={self.data!r})"


class FunctionsClient:
    """Supabase FunctionsClient-compatible interface backed by ZeroDB hooks API.

    Maps Supabase Edge Functions to ZeroDB's hooks/functions system.
    """

    def __init__(self, session, hooks_url):
        self._session = session
        # hooks_url is the flat /api/v1/hooks route -- Refs #11353.
        self._hooks_url = hooks_url

    def _find_hook_by_name(self, function_name):
        """Resolve a hook_name to its hook_id via list() -- the real API
        has no name-keyed lookup route (Refs #11353)."""
        for hook in self.list():
            if hook.get("hook_name") == function_name:
                return hook
        return None

    def invoke(self, function_name, invoke_options=None):
        """Invoke a serverless function via
        POST /api/v1/hooks/{hook_id}/invoke.

        Args:
            function_name: Name of the function (hook) to invoke.
            invoke_options: Dict with a `body` key, matching
                HookInvokeRequest's `payload` field. `headers`/`method`
                are NOT supported by the real route (it is always POST
                with a `{"payload": ...}` body) and are ignored if passed.

        Returns:
            FunctionResponse with the result.
        """
        hook = self._find_hook_by_name(function_name)
        if hook is None:
            raise ValueError(f"No hook found with hook_name '{function_name}'")

        options = invoke_options or {}
        payload = options.get("body", options) if isinstance(options, dict) else options

        resp = self._session.post(
            f"{self._hooks_url}/{hook['id']}/invoke",
            json={"payload": payload},
        )
        resp.raise_for_status()

        try:
            data = resp.json()
        except ValueError:
            data = resp.text

        return FunctionResponse(data=data, status_code=resp.status_code)

    def list(self):
        """List all available functions (hooks) via GET /api/v1/hooks.

        Returns:
            list of hook info dicts.
        """
        resp = self._session.get(self._hooks_url)
        resp.raise_for_status()
        return resp.json()

    def get(self, function_name):
        """Get info about a specific function (hook).

        Resolved via list() + hook_name match, then
        GET /api/v1/hooks/{hook_id} -- the real route is UUID-keyed, not
        name-keyed (Refs #11353).

        Args:
            function_name: Function (hook) name.

        Returns:
            dict with function info.
        """
        hook = self._find_hook_by_name(function_name)
        if hook is None:
            raise ValueError(f"No hook found with hook_name '{function_name}'")

        resp = self._session.get(f"{self._hooks_url}/{hook['id']}")
        resp.raise_for_status()
        return resp.json()

    def create(self, function_name, body=None):
        """Create/deploy a new function.

        No real equivalent exists: the real hooks API only registers a
        hook against an EXISTING first-party handler (hook_name must name
        a handler ZeroDB ships) -- it cannot deploy arbitrary function
        code like Supabase Edge Functions can (Refs #11353).
        """
        raise NotImplementedError(
            "zerodb-supabase: create() has no equivalent on the real "
            "ZeroDB hooks API -- it registers a hook against an existing "
            "first-party handler (POST /api/v1/hooks with event_type + "
            "hook_name matching a handler ZeroDB already ships), it does "
            "not deploy arbitrary function code. Register via "
            "zerodb-supabase's lower-level hooks client with a real "
            "handler name instead."
        )

    def delete(self, function_name):
        """Delete a function (hook).

        Resolved via list() + hook_name match, then
        DELETE /api/v1/hooks/{hook_id} (Refs #11353).

        Args:
            function_name: Function (hook) name.

        Returns:
            dict with result.
        """
        hook = self._find_hook_by_name(function_name)
        if hook is None:
            raise ValueError(f"No hook found with hook_name '{function_name}'")

        resp = self._session.request("DELETE", f"{self._hooks_url}/{hook['id']}")
        resp.raise_for_status()
        try:
            return resp.json()
        except ValueError:
            return {"deleted": True}
