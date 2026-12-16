"""An Action from one YAML connector action: fills in the request, signs it with the connection's secret, sends it
and shapes the answer. The secret only builds headers here; it is never in the step's recorded input or output."""

import base64
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote

import httpx

from app.connectors.address_guard import AddressGuard
from app.connectors.aws_signer import AwsSigner
from app.connectors.feeds import FeedReader
from app.connectors.ical_reader import IcalReader
from app.connectors.manifest import ActionSpec, ConnectorManifest
from app.connectors.session_tokens import SESSION_TOKENS
from app.connectors.stats_reader import StatsReader
from app.connectors.web_page import DEFAULT_MAX_CHARS, PageReader
from app.connectors.xml_reader import XmlReader
from app.engine.actions import Action, ActionContext, ActionError
from app.engine.flow_control import Rate, RateLimited
from app.templating import Template, TemplateError

RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}


class HttpAction(Action):
    def __init__(
        self,
        manifest: ConnectorManifest,
        name: str,
        spec: ActionSpec,
        client: httpx.AsyncClient,
        guard: AddressGuard | None = None,
    ) -> None:
        self.manifest = manifest
        self.spec = spec
        self.client = client
        self.guard = guard or AddressGuard()
        # the whole address is a param (http.request, web, rss): checked by address_guard.py
        self.chosen_address = spec.url.strip().startswith("{{ params.")
        self.key = f"{manifest.connector}.{name}"
        self.title = spec.title

    @property
    def needs_connection(self) -> bool:
        return self.manifest.auth.type != "none"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        params = self._checked(params)
        secret = await context.secret(self.manifest.connector) if self.needs_connection else {}
        if context.limiter is not None:
            limit = self.manifest.rate_limit
            rate = Rate(limit.requests, limit.per_seconds) if limit else None
            await context.limiter.acquire(context.tenant_id, self._bucket(context), rate)
        response = await self._send(params, secret)
        if self.manifest.auth.type == "session" and response.status_code in (401, 403):
            SESSION_TOKENS.forget(self.manifest, secret)  # session ended early: sign in again
            response = await self._send(params, secret)
        return self._result(response, params)

    async def _send(self, params: dict[str, Any], secret: dict) -> httpx.Response:
        signed = secret
        if self.manifest.auth.type == "session":
            signed = {**secret, "session_token": await SESSION_TOKENS.token(self.manifest, secret, self.client)}
        try:
            request = self._request({"params": params}, signed)
            if self.manifest.auth.type == "aws":
                AwsSigner(str(secret.get("access_key_id", "")), str(secret.get("secret_access_key", ""))).sign(request)
        except (TemplateError, ValueError) as error:
            raise ActionError(str(error)) from error
        if self.chosen_address:
            await self.guard.check(request.url.host, request.url.port)
        try:
            return await self._capped(await self.client.send(request, stream=True))
        except httpx.TimeoutException as error:
            raise ActionError(f"{self.key}: no answer in {self.spec.timeout_seconds:g} s", retryable=True) from error
        except httpx.TransportError as error:
            raise ActionError(f"{self.key}: {error}", retryable=True) from error

    async def _capped(self, response: httpx.Response) -> httpx.Response:
        """The full answer, up to max_response_mb; bigger fails the step."""
        limit = int(self.spec.max_response_mb * 1024 * 1024)
        chunks, size = [], 0
        try:
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > limit:
                    raise ActionError(f"{self.key}: the answer is bigger than {self.spec.max_response_mb:g} MB")
                chunks.append(chunk)
        finally:
            await response.aclose()
        # chunks are already decoded: drop the encoding and old length
        headers = {k: v for k, v in response.headers.items() if k.lower() not in ("content-encoding", "content-length")}
        read = httpx.Response(response.status_code, headers=headers, content=b"".join(chunks))
        read.request = response.request
        return read

    def _bucket(self, context: ActionContext) -> str:
        return f"{self.manifest.connector}:{context.connection_id or '-'}"

    @staticmethod
    def _retry_after(response: httpx.Response) -> float | None:
        """Retry-After as seconds or an HTTP date; None when absent or unreadable."""
        value = response.headers.get("retry-after", "").strip()
        if not value:
            return None
        if value.isdigit():
            return float(value)
        try:
            return (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
        except (TypeError, ValueError):
            return None

    def _checked(self, params: dict[str, Any]) -> dict[str, Any]:
        merged = {name: spec.default for name, spec in self.spec.params.items()}  # undeclared stay out
        merged |= params
        missing = [name for name, spec in self.spec.params.items() if spec.required and merged.get(name) is None]
        if missing:
            raise ActionError(f"{self.key} needs: {', '.join(missing)}")
        try:
            for name, spec in self.spec.params.items():
                spec.check(name, merged.get(name))
        except ValueError as error:
            raise ActionError(f"{self.key}: {error}") from error
        return merged

    def _request(self, scope: dict[str, Any], secret: dict) -> httpx.Request:
        settings = {name: secret.get(name, "") for name in self.manifest.auth.extra_fields}  # checked on save
        url = Template.render(self.spec.url, {**self._for_address(scope), "secret": settings})
        if not url.startswith(("http://", "https://")):
            scope_base = {"secret": secret, "env": self.manifest.env(secret)}  # may use extra fields
            base = Template.render(self.manifest.base_url, scope_base).rstrip("/")
            url = f"{base}/{url.lstrip('/')}" if url else base
        headers = {k: str(v) for k, v in Template.render(self.spec.headers, {**scope, "secret": secret}).items()}
        headers |= self._auth_headers(secret)
        query = Template.render(self.spec.query, scope) or {}
        if not isinstance(query, dict):
            raise TemplateError(f"{self.key}: the query must be an object")
        query = {k: v for k, v in query.items() if v is not None}
        if self.manifest.auth.type == "api_key" and self.manifest.auth.query_param:
            query[self.manifest.auth.query_param] = secret["token"]
        for name in self.manifest.auth.query_fields:
            query[name] = secret.get(name, "")
        body = Template.render(self.spec.body, scope) if self.spec.body is not None else None
        if isinstance(body, dict):
            body = {k: v for k, v in body.items() if v is not None}  # optional params left out
        if self.spec.body_format == "text":  # the value is the whole body (Cloudflare KV)
            content: dict[str, Any] = {"content": "" if body is None else str(body)}
            headers.setdefault("Content-Type", "text/plain")
        else:
            content = {"json": body} if self.spec.body_format == "json" else {"data": body}
        return self.client.build_request(
            Template.render(self.spec.method, scope).upper(),
            url,
            params=query or None,  # empty would drop the address's own query
            headers=headers,
            timeout=self.spec.timeout_seconds,
            **content,
        )

    def _for_address(self, scope: dict[str, Any]) -> dict[str, Any]:
        """The params as the address uses them: url_encode ones encoded (a/b -> a%2Fb)."""
        params = dict(scope["params"])
        for name, spec in self.spec.params.items():
            if spec.url_encode and params.get(name) is not None:
                params[name] = quote(str(params[name]), safe="")
        return {**scope, "params": params}

    def _auth_headers(self, secret: dict) -> dict[str, str]:
        auth = self.manifest.auth
        if auth.type == "bearer":
            return {"Authorization": f"Bearer {secret['token']}"}
        if auth.type == "oauth2":
            return {"Authorization": f"Bearer {secret['access_token']}"}
        if auth.type == "api_key":
            return {} if auth.query_param or auth.in_url else {auth.header: auth.prefix + secret["token"]}
        if auth.type == "session":
            return {auth.session.header: auth.session.prefix + secret["session_token"]}
        if auth.type == "basic":
            pair = f"{secret['username']}:{secret['password']}".encode()
            return {"Authorization": "Basic " + base64.b64encode(pair).decode()}
        return {}

    def _calendar(self, text: str, params: dict[str, Any]) -> list[dict]:
        """A calendar's events (ical), or its free stretches (ical_gaps)."""
        start, end = params.get("from") or "", params.get("to") or ""
        if self.spec.read_as == "ical_gaps":
            return IcalReader.gaps(IcalReader.events(text), start, end)
        return IcalReader.events(text, start, end, params.get("limit") or 500)

    def _kept(self, value: Any, params: dict[str, Any]) -> Any:
        """A list without items that have drop_items_with (unless keep_param is on)."""
        field = self.spec.drop_items_with
        if not field or not isinstance(value, list) or (self.spec.keep_param and params.get(self.spec.keep_param)):
            return value
        return [item for item in value if not (isinstance(item, dict) and item.get(field) is not None)]

    def _result(self, response: httpx.Response, params: dict[str, Any]) -> dict[str, Any]:
        try:
            body: Any = response.json()
        except ValueError:
            body = response.text
        if self.spec.read_as == "page" and response.status_code < 400:
            body = PageReader.read(response.text, str(response.url), params.get("max_chars") or DEFAULT_MAX_CHARS)
        if self.spec.read_as == "xml":  # errors too: AWS explains in XML
            try:
                body = XmlReader.read(response.text)
            except ValueError:
                body = response.text
        if self.spec.read_as == "feed" and response.status_code < 400:
            try:
                body = FeedReader.entries(response.text)
            except ValueError as error:
                raise ActionError(f"{self.key}: {error}") from error
        if self.spec.read_as in ("sdmx", "jsonstat") and response.status_code < 400:
            try:
                body = getattr(StatsReader, self.spec.read_as)(body)
            except ValueError as error:
                raise ActionError(f"{self.key}: {error}") from error
        if self.spec.read_as in ("ical", "ical_gaps") and response.status_code < 400:
            try:
                body = self._calendar(response.text, params)
            except ValueError as error:
                raise ActionError(f"{self.key}: {error}") from error
        if response.status_code in (429, 503):
            wait = self._retry_after(response)
            if wait is not None or response.status_code == 429:
                raise RateLimited(wait if wait is not None else 30, f"{self.key}: the service asked to slow down")
        if response.status_code >= 400 and response.status_code not in self.spec.accept_status:
            detail = body if isinstance(body, str) else str(body)[:500]
            raise ActionError(
                f"{self.key}: HTTP {response.status_code}: {detail[:500]}",
                retryable=response.status_code in RETRYABLE_STATUS,
                status=response.status_code,
            )
        scope = {"params": params, "response": {"status": response.status_code, "body": body}}
        try:
            if self.spec.ok_when is not None and not Template.render(self.spec.ok_when, scope):
                raise ActionError(f"{self.key}: the service reported an error: {str(body)[:500]}")
            if self.spec.output is not None:
                return {"value": self._kept(Template.render(self.spec.output, scope), params)}
        except TemplateError as error:  # unexpected answer shape
            raise ActionError(f"{self.key}: unexpected answer ({error}): {str(body)[:300]}") from error
        return {"status": response.status_code, "body": body}
