"""The YAML connector format: how to sign in and what each action sends (http_action.py runs it).
Example: catalog/slack.yaml.

Action templates see params (step inputs), secret (only in auth and headers) and response (only in output and
ok_when).
"""

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.templating import Template

SETTING = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class SessionSpec(BaseModel):
    """auth type session: the login is traded for a short-lived token kept in memory (e.g. WizCloud)."""

    url: str  # template over secret and env; relative to base_url unless it starts with http
    method: str = "GET"
    body: Any = None  # JSON sign-in body, a template over secret
    form: dict[str, str] | None = None  # or a form body (OAuth client_credentials, e.g. PayPal)
    basic: list[str] | None = None  # two login fields sent as Basic auth, e.g. [client_id, client_secret]
    fields: list[str] = Field(default_factory=lambda: ["token"])  # login fields a connection stores
    token: str = "{{ response.body }}"  # where the token is in the answer
    header: str = "Authorization"
    prefix: str = "Bearer "
    ttl_seconds: float = Field(23 * 3600, gt=0)


class AuthSpec(BaseModel):
    type: Literal["none", "bearer", "api_key", "basic", "oauth2", "session", "aws"] = "none"  # aws: aws_signer.py
    header: str = "Authorization"  # api_key: header carrying the key
    prefix: str = ""  # api_key: text before the key (Zammad: "Token token=")
    query_param: str | None = None  # api_key: send as this query parameter
    in_url: bool = False  # api_key: the key is part of the address (Discord webhooks)
    query_fields: list[str] = Field(default_factory=list)  # login fields also sent in the query (Trello)
    # Non-secret connection settings (subdomain, site name), seen as {{ secret.<name> }},
    # e.g. https://{{ secret.subdomain }}.zendesk.com/api/v2
    extra_fields: list[str] = Field(default_factory=list)
    choices: dict[str, list[str]] = Field(default_factory=dict)  # extra fields with a fixed set of values
    labels: dict[str, str] = Field(default_factory=dict)  # friendlier label in the connect form
    # Free-text extra fields (SSH fingerprints): native drivers only, never in an address.
    text_fields: list[str] = Field(default_factory=list)
    session: SessionSpec | None = None
    # oauth2 (PKCE; vault/oauth.py): URLs may use extra fields; the provider redirects to /soul/oauth/callback.
    authorize_url: str = ""
    token_url: str = ""
    scopes: list[str] = Field(default_factory=list)
    scope_separator: str = " "
    authorize_params: dict[str, str] = Field(default_factory=dict)  # e.g. access_type=offline (Google)
    client_auth: Literal["body", "basic"] = "body"  # how the client secret goes to token_url

    @model_validator(mode="after")
    def _session_needs_spec(self) -> "AuthSpec":
        if (self.type == "session") != (self.session is not None):
            raise ValueError("auth type session needs a session block, and only it")
        return self

    def check_settings(self, secret: dict) -> None:
        """Extra fields go into the address, so names only: no "/", "@", "#" or ":"."""
        for name in self.extra_fields:
            value = str(secret.get(name, ""))
            if name in self.text_fields:
                continue
            if not SETTING.fullmatch(value):
                raise ValueError(f"{name} may use letters, digits, '.', '-' and '_' only")
            if name in self.choices and value not in self.choices[name]:
                raise ValueError(f"{name} must be one of: {', '.join(self.choices[name])}")

    def endpoint(self, url: str, settings: dict) -> str:
        """An OAuth address with the extra fields filled in (check_settings runs first)."""
        return Template.render(url, {"secret": {name: settings.get(name, "") for name in self.extra_fields}})

    @property
    def secret_fields(self) -> list[str]:
        """What a connection stores: the login, then the extra fields."""
        login = {
            "none": [],
            "bearer": ["token"],
            "api_key": ["token"],
            "basic": ["username", "password"],
            "aws": ["access_key_id", "secret_access_key"],
        }
        if self.session is not None:
            return [*self.session.fields, *self.extra_fields]
        return login.get(self.type, ["client_id", "client_secret"]) + self.extra_fields


class RateLimitSpec(BaseModel):
    """At most `requests` calls per `per_seconds`, per connection (or per connector without one)."""

    requests: int = Field(gt=0)
    per_seconds: float = Field(gt=0)


class ParamSpec(BaseModel):
    type: Literal["string", "number", "integer", "boolean", "object", "array"] = "string"
    required: bool = False
    default: Any = None
    description: str = ""
    pattern: str | None = None  # the value must match, e.g. a key in the URL path
    url_encode: bool = False  # encoded where used (GitLab's group/project -> group%2Fproject)
    pick: str | None = None  # a `picks` name: the editor offers a menu

    def check(self, name: str, value: Any) -> None:
        if self.type in ("integer", "number") and value is not None:  # a number in an address: digits only
            if not re.fullmatch(r"-?\d+" if self.type == "integer" else r"-?\d+(\.\d+)?", str(value).strip()):
                raise ValueError(f"{name} must be a number")
        if self.pattern and value is not None and not re.fullmatch(self.pattern, str(value)):
            raise ValueError(f"{name} doesn't fit the expected form ({self.pattern})")


class ActionSpec(BaseModel):
    title: str
    description: str = ""
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] | str = "GET"
    url: str = ""  # templates allowed; relative to base_url unless http...; empty: base_url (none: native)
    query: Any = Field(default_factory=dict)  # a dict, or a template giving one
    headers: dict[str, str] = Field(default_factory=dict)
    body: Any = None
    body_format: Literal["json", "form", "text"] = "json"  # form: urlencoded (Stripe); text: as is (KV)
    params: dict[str, ParamSpec] = Field(default_factory=dict)
    ok_when: str | None = None  # e.g. "{{ response.body.ok }}" for errors inside a 200
    output: Any = None  # the step's result; default {"status", "body"}
    accept_status: list[int] = Field(default_factory=list)  # 4xx that are answers, not errors
    # "list": the result is a list, one entry per item (for_each).
    returns: Literal["list", "other"] = "other"
    read_as: Literal["json", "feed", "page", "xml", "ical", "ical_gaps", "sdmx", "jsonstat"] = (
        "json"  # feed: RSS/Atom (feeds.py); page: readable text (web_page.py); sdmx, jsonstat: stats rows
    )
    # For "list": an item's main fields, name -> meaning.
    # Unlisted fields may exist; listed ones are sure.
    item_fields: dict[str, str] = Field(default_factory=dict)
    # For "list": drop items with this field (GitHub lists PRs among issues with "pull_request"),
    # unless the boolean param keep_param is true.
    drop_items_with: str | None = None
    keep_param: str | None = None
    timeout_seconds: float = 60
    max_response_mb: float = Field(20, gt=0, le=200)  # a bigger answer fails the step


class AccessProbe(BaseModel):
    """One area a login may reach: a harmless read tried after Test; may use earlier probes' answers."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    title: str  # shown to people: "DNS records"
    actions: list[str] = Field(default_factory=list)  # the actions this area stands for
    # What it was tried on, a template over probes (permissions may differ per zone).
    checked_on: str = ""
    call: ActionSpec


class PickList(BaseModel):
    """What a person can pick from (a project, a board), via a list action."""

    action: str  # a list action here; its required params go in `params`
    value: str  # the field kept from each item, like id or owner.login
    label: str = ""  # the field shown; value when empty
    params: dict[str, Any] = Field(default_factory=dict)  # fixed params (like a page size)


class ConnectorManifest(BaseModel):
    connector: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    version: int = 1
    # http: requests. Others use a native driver (connectors/native/); their YAML names actions and params.
    driver: Literal["http", "mysql", "postgresql", "sftp", "imap", "smtp"] = "http"
    title: str
    description: str = ""
    base_url: str = ""
    auth: AuthSpec = Field(default_factory=AuthSpec)
    rate_limit: RateLimitSpec | None = None
    actions: dict[str, ActionSpec]
    # The Test button: a harmless read needing a valid login; its output names the account. No params.
    # No params.
    test: ActionSpec | None = None
    help: list[str] = Field(default_factory=list)  # "How to connect" steps
    help_url: str = ""  # where to start
    access: list[AccessProbe] = Field(default_factory=list)  # what Test also checks
    # "environment" field; templates see it as {{ env.<name> }}.
    environments: dict[str, dict[str, str]] = Field(default_factory=dict)
    picks: dict[str, PickList] = Field(default_factory=dict)  # a param's `pick` names (editor menu)

    @model_validator(mode="after")
    def _picks_fit(self) -> "ConnectorManifest":
        for name, pick in self.picks.items():
            action = self.actions.get(pick.action)
            if action is None or action.returns != "list":
                raise ValueError(f"pick {name!r}: {pick.action!r} is not a list action of this connector")
            missing = [p for p, spec in action.params.items() if spec.required and p not in pick.params]
            if missing:
                raise ValueError(f"pick {name!r}: the action also needs {missing}")
        for action_name, action in self.actions.items():
            for param, spec in action.params.items():
                if spec.pick and spec.pick not in self.picks:
                    raise ValueError(f"{action_name}.{param}: no pick list named {spec.pick!r}")
        return self

    @model_validator(mode="after")
    def _environment_field(self) -> "ConnectorManifest":
        if self.environments:
            if "environment" not in self.auth.extra_fields:
                self.auth.extra_fields.append("environment")
            self.auth.choices["environment"] = list(self.environments)
        return self

    def env(self, secret: dict) -> dict[str, str]:
        return self.environments.get(str(secret.get("environment", "")), {})

    @field_validator("actions")
    @classmethod
    def _action_names(cls, actions: dict[str, ActionSpec]) -> dict[str, ActionSpec]:
        bad = [name for name in actions if not name.replace("_", "").isalnum()]
        if bad:
            raise ValueError(f"Action names may use letters, digits and _ only: {bad}")
        return actions
