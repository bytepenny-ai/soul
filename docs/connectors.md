# Writing a connector

A connector is one YAML file in `app/connectors/catalog/`. Soul loads it at start, and each action becomes a
workflow step (`<connector>.<action>`) and an agent tool. `tests/test_connectors.py` checks that every action builds
a request.

```yaml
connector: zendesk                 # lower case, letters, digits and _
title: Zendesk
base_url: "https://{{ secret.subdomain }}.zendesk.com/api/v2"
auth:
  type: basic                      # none | bearer | api_key | basic | oauth2 | session
  extra_fields: [subdomain]        # settings stored with the login, which aren't secret
rate_limit: {requests: 200, per_seconds: 60}   # per connection, shared by all workers
actions:
  create_ticket:
    title: Create a ticket
    method: POST
    url: /tickets.json             # relative to base_url, or a full https:// URL
    body:                          # JSON; body_format: form for form-encoded APIs, text to send the value as it is
      ticket: {subject: "{{ params.subject }}", comment: {body: "{{ params.text }}"}}
    params:                        # the step's inputs, also the tool schema agents see
      subject: {type: string, required: true}
      text: {type: string, required: true}
    ok_when: "{{ response.body.ok }}"    # for APIs that answer 200 with an error inside
    output: {id: "{{ response.body.ticket.id }}"}   # what the step returns
test:                              # the Test button: a harmless read, no params
  title: Check the connection
  url: /users/me.json
  ok_when: "{{ response.body.user.id }}"
  output: "{{ response.body.user.name }}"   # names the account in the answer ("Works: Dana")
```

Every connector with a login needs a `test` (`tests/test_connection_test.py` checks it).

**What templates see:**
- `params` everywhere.
- `secret` only in `base_url` and `headers`. It's never recorded in a step's input or output.
- `response` in `ok_when` and `output`.

**Encodings:** wrap a value as `{$base64url: ...}`, `{$base64: ...}` or `{$json: ...}`.

**`auth` fields by type:**

| type | Login fields | Settings |
|---|---|---|
| bearer | `token` | |
| api_key | `token` | `header` (with `prefix` written before the key, like Zammad's `Token token=`), or `query_param` to send it in the query |
| basic | `username`, `password` | |
| oauth2 | `client_id`, `client_secret` | `authorize_url`, `token_url` (both may use the extra fields, like `{{ secret.environment }}`), `scopes`, `authorize_params`, `client_auth` (`body` or `basic`) |
| session | `token`, or `session.fields` | `session`: `url` (a template over `secret` and `env`), `method`, `body` (JSON, a template over `secret`), `fields` (the login fields; default `[token]`), `token` (where the session token is in the answer), `header`, `prefix`, `ttl_seconds`. The login is traded for a session token, kept in memory only and fetched again when it ends or is refused (401/403). Examples: `hashavshevet.yaml` (GET with the key in the path), `morning.yaml` (POST with client id and secret). |

**More options:**
- `auth.choices: {environment: [tsandbox, production]}`: an extra field that takes one of a few values (a list in
  pAIring's form).
- `environments: {production: {api: ..., auth: ...}, sandbox: {...}}`: for services whose sandbox differs in more
  than one host. Each connection picks one with an `environment` field (added, with its choices, automatically), and
  `base_url` and the session sign-in see the chosen one as `{{ env.api }}`. Example: `morning.yaml`.
- `access`: what Test also checks a login can reach, for services whose tokens have permissions (Cloudflare,
  GitLab). Each probe is a harmless read: `{name, title, actions: [the actions it stands for], checked_on, call}`.
  A probe's `call` may use earlier probes' answers (`{{ probes.zones.body.result.0.id }}`); `checked_on` says what
  it was tried on (permissions can differ per zone). Results are yes, no (401/403) or unknown, kept on the
  connection (`meta.access`); the draft check refuses a step whose action the account was refused. Writes are
  never tried. Example: `cloudflare.yaml`.
- A param's `url_encode: true`: encoded where the address uses it (GitLab's `group/project`).
- A param's `pattern`: the value must match it, for values that go into the URL path, like Priority's
  `CUSTOMERS('{{ params.key }}')`, so data from an earlier step can't change the address.
- An action's `accept_status: [400]`: answers with these codes are results, not errors (a test that only needs to
  know the login was accepted).

**`read_as` (how an answer is read):** `json` (default), `feed` (RSS/Atom into a list of entries), `page` (a web page as
text), `xml`, `ical` (a calendar link, `.ics`, into a list of events: `ical.yaml`) and `ical_gaps` (the free stretches
between a calendar's events, for `from` and `to`). Actions whose address is a param are checked by the address guard.
