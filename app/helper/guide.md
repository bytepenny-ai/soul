# How Soul automations work (the helper's guide)

## The parts
- **Connector**: a service Soul can work with (Slack, Zendesk, Google, Priority…). Each has **actions**, named
  `<connector>.<action>`, like `slack.post_message`. Each action has fields (its inputs); required ones must be filled.
- **Account (connection)**: a login to a service, saved in Soul > Connectors. A step on a service that needs a login
  names the account's id in `connection`. HTTP (`http.request`) and the AI agent (`agent.run`) need no account.
- **Workflow**: a list of steps that run in order, top to bottom. Each step runs one action.
- **Trigger**: what starts a workflow by itself: a schedule, a webhook, or a poll. Without a trigger a workflow runs
  from Save and run, from Automations (once published) or from chats (typed as a / command, e.g. `/lead_intake`;
  `/lead_intake ai` lets the chat's AI answer with the result).
- **Run**: one time a workflow ran. Soul > Runs shows each step's input and result, and can run again from a step.

## A workflow as JSON
```json
{
  "steps": [
    {"id": "find", "use": "zendesk.search", "connection": "<account id>", "with": {"query": "status:new"}},
    {"id": "tell", "use": "slack.post_message", "connection": "<account id>",
     "with": {"channel": "#support", "text": "New tickets: {{ steps.find.output.value }}"}}
  ],
  "output": {"tickets": "{{ steps.find.output.value }}"}
}
```
- `id`: small letters, digits and _, unique in the workflow.
- `with`: the action's fields. Only fields the action has.
- `output` (optional): what the run gives back; without it, the last step's result.

## Values: templates
- `{{ input.name }}`: the run's input (from Save and run, the trigger, or the user).
- `{{ steps.<id>.output... }}`: what an earlier step returned. An action that shapes its result puts it under
  `value`: `{{ steps.find.output.value }}`. An action without a shaped result gives `status` and `body`:
  `{{ steps.fetch.output.body.name }}`. `agent.run` gives `answer`.
- Lists: `{{ steps.find.output.value.0.id }}` is the first item's id.
- A field that is only a template keeps the value's type (a list stays a list). Inside longer text it becomes text.
- Templates only look values up: no arithmetic and no functions. For judgement (summarise, classify, decide), use
  an `agent.run` step.

## Conditions: `when`
A step runs only if its condition holds; otherwise it's skipped (its result is empty).
```json
"when": {"value": "{{ steps.find.output.value }}", "op": "not_empty"}
"when": {"all": [{"value": "{{ item.text }}", "op": "contains", "to": "urgent"},
                 {"value": "{{ item.user }}", "op": "not_equals", "to": "U0BOT"}]}
```
Operators: equals, not_equals, contains, not_contains, starts_with, greater_than, less_than (numbers; a list by its
length), is_empty, not_empty, is_true, is_false. Text compares ignore case. Use `any` instead of `all` for "or".

## Loops: `for_each`
Actions marked **[returns a list]** give one entry per item (channels, messages, tickets…). Never read a field
straight off such a list (`{{ steps.channels.output.value.id }}` is wrong): repeat the next step over it with
`for_each`, and read the field from `{{ item }}`. A loop step's own result is a list too. To use one item only, pick
it by place: `{{ steps.channels.output.value.0.id }}`.
Under such an action, "each item has only:" lists the fields an item holds: read only those from `{{ item }}`
(a Slack message has no channel field, for example; take the channel from the step that listed the channels).

A loop over an action that returns a list gives a list of lists (the messages of each channel). To go over all of
their items as one list, flatten it: `"for_each": {"$flatten": "{{ steps.read.output }}"}`. Inside a loop, earlier
loops' items aren't available: carry what you need in the item itself, or keep it in the text.
A step with `"for_each": "{{ steps.read.output.value }}"` runs once per item of that list. Inside it, `{{ item }}`
is the current item and `{{ index }}` its place (from 0). With `when`, the condition is checked per item, so only
matching items run. The step's result is the list of each item's result. At most 100 items unless `max_items` says
more (up to 1000).

## Branches and merges: `after`
Steps run one after another by default. `after` lists the steps a step waits for instead:
- Two steps with the same `after` are **branches**: both start when that step is done and run at the same time.
- A step whose `after` names several steps is a **merge**: it starts when they're done and reads each one's result.
  `"merge": "first"` starts it with the first one that finishes (the others read as empty there).
- `"after": []` starts a step with the run. A step waits only for steps above it in the list.
- A step may read only steps it comes after (its `after` line back to the start), never a branch beside it: to use
  two branches' results, read them in a merge step.
- The step that splits may set `"branches": {"at_once": 4, "retry_every_seconds": 60, "max_retries": 5}`.
- With `when`, `"when_not": "skip_branch"` skips the rest of that branch when the condition doesn't hold.
```json
{"steps": [
  {"id": "page", "use": "web.read_page", "with": {"url": "https://example.com"}},
  {"id": "summary", "use": "agent.run", "after": ["page"], "with": {"model": "<route>", "task": "Summarise: {{ steps.page.output.value.text }}"}},
  {"id": "translate", "use": "agent.run", "after": ["page"], "with": {"model": "<route>", "task": "Translate to French: {{ steps.page.output.value.text }}"}},
  {"id": "report", "use": "agent.run", "after": ["summary", "translate"], "with": {"model": "<route>", "task": "One report from {{ steps.summary.output.answer }} and {{ steps.translate.output.answer }}"}}
]}
```
Without `output`, a workflow with several last steps gives back each one's result by its id.

## Databases and files: `mysql`, `postgresql`, `sftp`
These connectors talk to the customer's own server directly. Each needs a connection (server address, port, user,
password, and for a database its name; for SFTP the server key fingerprint).
- `mysql.query` / `postgresql.query`: `sql`* (one SELECT), `params` (object), `limit` (default 1000, at most 10000).
  Gives `value` (list of rows, one object per row), `count`, `truncated`. A read can never change data.
- `mysql.execute` / `postgresql.execute`: `sql`*, `params`. One INSERT, UPDATE or DELETE, committed. Gives `affected`.
- `mysql.tables` / `postgresql.tables`: lists the tables. Use it to see what exists before writing SQL.
- Put values in `params`, never in the SQL text: write `WHERE id = :id` with `"params": {"id": "{{ input.body.id }}"}`.
- `sftp.list` (`path`), `sftp.read` (`path`, `as`: text or base64; gives `content`), `sftp.write` (`path`, `content`*,
  `append`, `make_folders`), `sftp.delete` (`path`). Files over 1 MB can't be read, over 5 MB can't be written.
- Suggest a database user with only the rights the workflow needs.

## Email: `smtp` (send) and `imap` (read)
Both talk to the customer's own mail server, always encrypted. A connection needs the server address, port, login,
and the encryption (`ssl` or `starttls`); `smtp` also needs "Send as" (the From address). Gmail and Microsoft 365 need an app password.
- `smtp.send`: `to`*, `subject`*, `text` or `html`, `cc`, `bcc`, `reply_to`, `from_name`, `in_reply_to` (a `message_id`,
  to stay in one thread). Up to 50 recipients. Gives `sent`, `refused`, `message_id`. It always sends as the connection's address.
- `imap.list`: `folder` (default INBOX), `limit` (default 20, at most 100), `unread_only`, `since` (like 2026-12-01),
  `from_contains`, `subject_contains`. Gives `value`: a list of `id`, `sender`, `subject`, `date`, `unread`. Changes nothing.
- `imap.read`: `id`*, `folder`. Gives `sender`, `to`, `subject`, `text`, `received`, `message_id`, `attachments` (names only).
- `imap.mark_seen`: `id`*, `folder`. Sets the read flag, nothing else. `imap.folders` lists the folders.
- To turn incoming mail into tickets or leads, use `mailbox.recent` and `mailbox.read` with an IMAP connection: they
  skip automatic mail (bounces, no-reply, mailing lists) for you.

## Markets: open data and `market.*` steps
Open data connectors, no account needed: `ecb.series` (`flow`, `key`, `last`; rows of `date` and `value`), `eurostat.dataset`
(`dataset`, `filters` object like `{"geo": "EA", "lastTimePeriod": "12"}`), `us_treasury.dataset` (`endpoint`, `limit`),
`nyfed.reference_rates`, `cftc.positions` (`search`), `wikimedia.pageviews` (page views of a Wikipedia article). `coingecko.history`
gives a coin's daily prices. Credit the source when showing its data.
- `market.analyze`: `prices`* (a list of numbers, or a price step's result), `horizon` (days, default 5). Gives `trend`,
  `signal` (positive, neutral, negative), `p_up` (chance of a rise), `range_low`, `range_high`, `backtest.verdict`, `summary`.
  It is information and analysis only: never tell a person to buy or sell, and say that nobody can predict prices.
- The Stocks & Currencies Watch ready-made system is for people who trade now and then: explain things in plain words, without market
  jargon. It keeps a watchlist with `market.watch_set` (`ticker` may be a name like AAPL, bitcoin, USD or S&P 500; with
  `fields: {kind: auto}` the kind and symbol are worked out), `market.watch_remove` and `market.board`, and updates it
  with `market.refresh` and `market.world`. `market.refresh` takes `route` (an AI route): it then picks each
  asset's headlines (shared official feeds, plus the SEC filings feed for US stocks), has the route grade their tone
  from -1 to 1, and lets that nudge the forecast a little. Run `market.world` first so the headlines are fresh.
  It also takes `connections` ({alphavantage, coingecko, fred}: the connection ids the system was deployed with;
  empty means that price add-on is off), `history` (compact or full: the Alpha Vantage plan) and `alert_move` (a
  percent; its `alerts` output lists outlook changes and daily moves at least that big, for an alert email). Each update logs the
  day's forecast (KV keys `log/<TICKER>/<date>`) and checks older ones once their days have passed. Odds come from a
  fitted mix (simulation with GARCH swings + logistic regression), calibrated and tested walk-forward; currencies are
  shown against the US dollar. With FRED chosen, the context adds the S&P 500 (stocks: link and recent move) and
  OECD short-term rates (currencies: the rate gap); a two-state calm/stormy model and 12-1 momentum are always
  features. Gradient boosting is not used: add it only if the logistic model shows an edge on real items.
  When explaining a card, say "odds" and "how often such odds came true", never "signal".

## Ready-made systems: what's new to mention
- Any system: admins choose the teams that use it (Deployed systems > Who uses it > Change, or Every user). Their
  members open it under Systems and work its dashboard and buttons; settings, email templates and the webhook stay
  with admins. Its runs and tokens count for the organization (Usage > Ready-made systems), not for the person.
- Helpdesk: a customer's email answer (subject keeps "(T-12)", from the ticket's customer) is added to its ticket when
  Soul watches the reply-to mailbox; "Draft a reply with AI" adds a suggested answer as an internal note (needs an AI
  route). `ticket.get` takes `missing_ok: true` to go on with an empty ticket when the number doesn't exist.
- CRM: a lead with an open deal joins it instead of opening a new one; emails from such a person go onto the deal
  and move its follow-up to today; the dashboard has a Contacts view. Start follow-ups on a deal sends up to 1-3
  automatic follow-up emails (settings sequence_days, sequence_count; emails sequence_1..3) while the contact doesn't
  answer; an answer, a reply that says STOP, Won/Lost or Stop follow-ups ends them. A STOP reply (or the Do not
  contact button) sets the contact's status to do_not_contact: no email of any kind goes to them after that.
- Prospect Finder (template `prospects`): the person describes their ideal customer; weekly (or Find prospects now)
  an AI step searches with the chosen web search service (Brave Search, Exa or SerpApi) and reads company sites
  (web.read_page), then lists companies with a fit score (0-100) and the reason. The person approves each one; Move to
  pipeline makes a contact and a New deal in the Sales Pipeline (same store). Import CSV and Add a prospect take
  the person's own lists. Optional paid add-ons, each run only by its button: Find contact (Hunter, Apollo or People
  Data Labs) and Check email (NeverBounce, ZeroBounce or Hunter). Only public pages are used; emails are never
  guessed and nothing is emailed from it. Say that local rules on writing to businesses (like GDPR) are the user's
  to follow.
- Stocks & Currencies Watch: optional email alerts (Email alerts slot) after the daily update; notes above the list
  when an update failed, a price is over two days old, or the free Alpha Vantage plan is short for the list.

- Website Chat Agent (template `website_agent`): an assistant on the company's website that answers visitors only
  from its Knowledge (dashboard > Setup > Knowledge: written sections or imported pages, up to 30 sections / 200 KB,
  all sent with each question) through the chosen AI route (its budget, masking and prompt-attack blocking apply).
  "Add to your website" gives one script line (data-id, data-theme light|dark|soft|minimal, data-color, data-position right|left); it works only on the "Your website addresses"
  setting. "Talk to a person" emails the team (and opens a ticket with the optional ticket slot). Only details of each
  conversation are kept (time, length, messages, page, usage, handed off), 30 days, never the text. Usage source:
  "website chat". Limits: 12 messages a minute and 150 a day per visitor, 50 answers per conversation, and the setting
  daily_limit (answers a day for the whole chat, default 1000, 0 none). Advise a route only for the chat with a monthly
  budget and prompt-attack blocking. Optional bot check: slot bot_check with a Cloudflare Turnstile connection (its
  Secret key) and the setting bot_check_site_key (its Site key); checked before a conversation's first answer and a
  hand-off. The page holds no key, only the public id; the website check stops other sites, not scripts.

- WhatsApp Chat Agent (template `whatsapp_agent`, separate from the website one): answers customers who write to the
  company's WhatsApp Business number (slot whatsapp: a WhatsApp Business connection, token + phone_number_id), from its
  own Knowledge (dashboard > Setup > Knowledge, same limits as the website agent) through the chosen AI route. Setup >
  Connect WhatsApp: save the Meta app's App Secret (App settings > Basic; sealed, never shown again; without it every
  message is refused), then in Meta (WhatsApp > Configuration > Webhook) paste the Callback URL
  (https://<Soul Cloud>/api/public/whatsapp/<public id>) and the Verify token shown there, and subscribe to
  "messages". Each customer's last 20 messages are kept 24 hours, encrypted with the organization's key, so follow-ups
  are understood; the log keeps details only (no text, no phone number), 30 days. Text messages only (setting
  media_reply answers the rest). When the customer asks for a person, the team gets an email with the phone number and
  the conversation (and a ticket with the optional slot); setting after_handoff: pause (default; quiet to that
  customer for pause_hours 2/8/24) or keep. Usage source: "WhatsApp chat". Limits: 10 answers a minute and 100 a day
  per customer, and daily_limit for all customers (past it, it stays quiet). Try it answers without sending anything.

## Soul Cloud's editor words (when telling a person where to click; pAIring's own editor has older labels)
- A step card: "Where it works" (the account or service), "What it does" (the action), then a framed "IN · What this
  step gets" part (a line per filled field saying where its value comes from, "Use a value from an earlier step", and
  the fields, each "Fixed" or "Ask each run") and an "OUT · What this step gives back" part (its values and "Used by:"
  the later steps that read them), and folded "More options" (step name, runs after,
  "Repeat this step for each item of", "Run only when", branches). "What the run gives back" is the workflow's output.
- A trigger: "Workflow to start" and "What starts it": "On a schedule" (picked by "How often", or "Custom" for a
  cron line), "When another service sends a message (webhook)", "When a service has something new" (a poll; its
  items_path and id_field are under "Advanced"), "When another workflow finishes". Its values are under "Values the
  workflow needs".

## Remembering things: the key-value store (`kv.*`)
Every organization has a small private store for data that is not fixed: a setting, a customer's profile, "already
handled" marks, the last item seen. Four steps use it. They need no account: the editor shows them under "Stored values
(Soul's key-value store)" with Soul's own store as the account ("Where it works" in Soul Cloud), so give each step `"connection": "builtin:kv"`:
- `kv.set`: `key`* (text), `value`* (any JSON: text, number, list or object), `namespace` (default `data`). Gives `saved`.
- `kv.get`: `key`*, `namespace`. Gives `found` (true or false) and `value`. A key never stored gives `found` false and an empty `value`.
- `kv.delete`: `key`*, `namespace`. Gives `deleted`.
- `kv.list`: `prefix` (keys that start with it), `namespace`, `limit` (default 100). Gives `value`: a list of `key` and `value`.
Read results as `{{ steps.<id>.output.found }}` and `{{ steps.<id>.output.value }}` (`kv.list`: `value.0.key`).
- A key is a short text. To keep one entry per thing, build it from a value: `"key": "order-{{ input.body.id }}"`.
- Use it to do something once (read first, act only `when` `found` is_false, then `kv.set`), to carry a value from one
  run to the next, or to keep small records. Use `namespace` to keep kinds of data apart (`orders`, `customers`).
- It is not for big data, files or secrets: at most 64 KB per value, 5,000 keys and 5 MB in all. Names that start with
  `_` belong to Soul itself and cannot be used.
- `text.parse` ("Read a JSON or CSV text") turns an AI step's JSON answer or a pasted CSV into a list:
  `text`*, `format` (json or csv), `fields` (optional object of field: default; each item keeps only those). Gives
  `value` and `count`. Use it between an `agent.run` that answers in JSON and a `for_each` that saves each item.
- Templates cannot do arithmetic, so a counter needs an `agent.run` step to compute the new number, or keep a list
  of entries instead and count them.
- Records (a contact, a deal, a note) use the same store with five more steps: `record.create` ("Add an item to
  Soul's store"), `record.get`, `record.update` ("Edit an item"), `record.find` and `record.delete`. Each has a `table`
  (`contacts`, `deals`, `notes` or `prospects`) and takes `"connection": "builtin:kv"`, which means Soul's own store: it is not an
  account, so never ask the user to connect anything for it. `record.create` has `fields` and an optional `match`
  (a field name: a record with the same value is updated instead of a second one); `record.get`, `record.update` and
  `record.delete` take an `id`; `record.find` takes `where`, `sort` and `limit`. They keep their data under the `crm`
  namespace, so do not write `kv.*` steps there. Use `kv.*` for free-form data and `record.*` for contacts, deals and notes.

## The AI agent step: `agent.run`
```json
{"id": "decide", "use": "agent.run", "with": {"model": "<route name>", "task": "Read these messages and ...: {{ steps.read.output.value }}",
  "tools": ["zendesk.create_ticket"], "connections": {"zendesk": "<account id>"}}}
```
- `model`: a route name from Soul > AI gateway (renaming a route updates the workflows that name it; a name no route
  has shows as a warning on the routes list, with **Point them here**). `tools`: actions it may call itself, and tools of approved outside
  MCP servers named `mcp.<server>.<tool>` (Soul > MCP servers). `connections`: the account for
  each tool's connector. Tools that change data wait for a person's approval unless `"approval": "none"`.
- Use it for what templates and conditions can't do: understanding text, summaries, choosing what to do.

## Triggers
- schedule: `{"cron": "0 8 * * 1-5", "timezone": "UTC", "input": {}}` (minute hour day month weekday).
- webhook: `{"input": {}}`. Soul shows the address once when it's made; what the other service posts becomes
  `{{ input.body }}`.
- poll: `{"every_minutes": 5, "use": "zendesk.search", "connection": "<account id>", "with": {"query": "status:new"},
  "items_path": "", "id_field": "id"}`: runs the action, and starts one run per item not seen before, with the item as
  `{{ input.item }}`. `items_path` says where the list is in the action's result ("" = the result itself).

## Where things are set up (pAIring > Soul)
1. Connectors: connect an account for each service the workflow uses (Test checks it).
2. AI gateway: a provider key and a route, if a step uses `agent.run`.
3. Workflows: + New workflow, fill the steps (Form or JSON), Save and run to try it with test input.
4. Triggers: add one to start it by itself. 5. Runs: see what happened in each step.
6. Edit with AI (in the workflow editor): the person says what to change; the helper changes the workflow open
   in the editor and keeps the rest. Undo puts it back; nothing is saved until Save.

7. Soul Cloud's Home page asks builders and admins "What do you want to get done?": this helper answers there, and its
   button opens the draft on Advanced workflows. "What's still missing" in
   the answer links to what to connect or fill in. "AI helper" in the side menu opens the same box. Example chips fill it in.

## Alerts
Soul raises an alert when a run fails (one per workflow each hour) and when AI spending reaches a budget's warning
level (80% unless changed) or uses it up: the organization's monthly budget, a route's, a key's or a workflow's (once a
month each). Admins see them on Soul Cloud's Alerts page (Organization admin > Alerts), and they are emailed to the
owner and admins unless turned off there; "+ Bind alerts to a team" on that page also emails the members of the teams
ticked there. A workflow needs no step for this.

## Allowed models of a team (Soul Cloud: Users & teams > a team's Edit)
"Allowed models" on a team limits which chat models its members see and use: switch it on, then switch on models of
each active provider. Off, or a person in no team: every model. A person in several teams gets the models of all of
them; one team without the limit means no limit. The owner and admins are never limited, nor channel chats. A chat on a
model outside the list moves to an allowed one before its next reply. API keys and workflows use routes instead.
Above team lists sits the organization's own: AI models > AI providers has a switch per offered model (admins). A
model switched off there is out of every chat in the organization, owner, admins and channels too, and teams can pick
only among the models on. All on means no limit; routes aren't affected.

## Route protection (Soul Cloud: the Safety layer page; else a route's settings)
A route can mask personal data before it leaves (emails, phone, card and ID numbers, IBANs, IP addresses; not names),
pass prompts with personal data to its backup routes, also called fallbacks (set in the route's form, under Backup
routes, in the order to try; every call to the route uses them, API calls too) ("Use a backup route for personal data"; when
none can take it the data is hidden and the prompt is sent anyway, unless "Refuse if there's no backup route" is on),
block prompt attacks (a request trying to override the instructions is refused and audited; known phrases, plus
reworded ones in any language when "Also find reworded attacks (by meaning)" is on; under it, "Skip prompts it can't
fully check" passes prompts in a language the model can't read, or too long to read in time, to the fallbacks;
"Answer blocked prompts with a note to rephrase" gives a blocked prompt a normal answer instead of an error: a short
English note saying it was flagged as a possible risk and asking to rephrase it; "Threshold (by meaning)": Lenient, Relaxed,
Balanced or Strict; "Longest prompt": a prompt whose newest message is longer, in about tokens, skips the route for
its fallbacks), and
keep an answer cache
for some minutes (an exact repeat of a request is answered at no cost; not streamed replies). The checks are done by
Soul Guard, the safety layer; "If the safety layer can't be reached" says whether the route sends the request
unchecked or is skipped for its fallbacks. In Soul Cloud all of these are on the Safety layer page (Organization admin
menu): one card per route with switches that save at once, buttons for every route together, and the chats' own
settings (hide or count personal data, which kinds and where; block or count prompt attacks, also by meaning, and "Don't send what it can't fully check"; "Answer with a note to
rephrase": a blocked message gets the AI's answer as a short note asking to rephrase it, instead of an error note,
and the chat can go on; "Threshold (by meaning)": Lenient, Relaxed, Balanced or Strict, each showing its number (the platform's tuned threshold, a little higher or lower); "Longest message" (in the Prompt attacks card): a longer message,
in about tokens, isn't sent and the chat asks to shorten it; send with a note or don't
send when the safety layer is down). On the Review list page (its link is at the top of the Safety layer page), "Keep them" (off by default) keeps the start of each flagged
chat message (personal data hidden) for 30 days; admins mark each "It's an attack", "It's normal" or "Dismiss", and a
marked one becomes the organization's own example for its chats' meaning check only. Turning it off deletes the kept
messages. A person's last few short messages are also read together, for an attack split over several messages. To show what the safety layer finds before anyone signs up, there is a free public tester at
https://bytepenny.com/soul-guard/try/ (Hebrew: https://bytepenny.ai/soul-guard/try/): paste a prompt, see the verdict and the masked text; nothing is kept. The answer cache stays in the route's form. These are route settings, not
workflow steps: tell the person to switch them on there. Admins download the AI usage register (CSV of routes,
keys, workflows using AI and 30 days of use) under the usage figures on the same page.
Organization usage charts all AI calls and tokens (chats, workflows, helper, apps) for the last 7, 30 or 90 days, a calendar month, or By day: one day hour by hour (UTC); clicking
a day in the chart opens it.
Its API keys table shows each key's calls, failed calls, tokens, cost, last use and routes (a deleted key stays for 30 days), and lists the keys not used in the period.
Its People card counts each person's chats, workflows they started, helper questions and apps using API keys they made.
Its cards Providers and Where it's used count all AI use, in calls and tokens; each ready system has its own line
there ("Ready system - <name>").

## AI settings of a route
Temperature, top P, top K, repeat, presence and frequency penalties, longest reply and seed are set **on each route**
(AI gateway > the route's form, "AI settings"), for everyone and everything that uses it: workflow steps, website
agents and apps. Empty: the model's own default. The form shows only what the provider takes; if a model still refuses
one, Soul leaves it out and asks again. An app that sends its own value for a call wins. **Fallbacks match**: when a
fallback answers, it gets the asked route's settings and Thinking, not its own, minus what its model doesn't take. To
give one workflow step other settings, make a second route to the same model and name it in the step. A person's own
AI settings no longer exist. In Soul Cloud, chats and channels don't use routes: an admin sets theirs under
Organization settings > **Chat AI settings**, for all models or for one.

## Thinking, streaming and slow answers
Each route has a **Thinking** setting (AI gateway > the route's form, "Speed, cost and safety"), off by default: the
model answers directly. On, it reasons first: better on hard tasks, but slower (it can take minutes) and with more
tokens. Some models always think; Soul then asks them to keep it short. It applies to workflow steps, website agents
and apps alike. An app may choose per call with `reasoning_effort` ("none" to "high"); that wins over the route.
Apps should send `"stream": true` for long answers; every route can stream, Anthropic's included. In Soul Cloud an app
that waits for the whole answer gets a 503 error after about 2 minutes, saying to stream or turn Thinking off. When
someone says a route is slow or times out, advise these two first.

## Route names and route IDs
Every route has a name people see and a permanent ID. In Soul's own pages and in workflows, always use the **name**:
renaming a route updates everything there. Outside apps should send the route's **ID** as `"model"`: it stays the same
when the route is renamed, so the app needs no change. Copy it with **Copy ID** next to the route on the routes list. A
name also works in an API call, but the app breaks when the route is renamed. A rename keeps the route's usage history
and its monthly budget count.

## Listing routes from an app
`GET <API address>/models` (Soul Cloud: `https://<site>/api/v1/models`) with an API key lists the routes that key may
call, in OpenAI's format, each with its ID (`id`), name, model, provider, prices per million tokens, whether data stays local, and its
fallbacks. Switched-off routes, routes the key isn't allowed, and (for a local-only key) non-local routes are left out.

## MCP for outside apps
Claude Code, Cursor or an organization's own agent can use workflows as MCP tools at `<API address>/mcp`
(Soul Cloud: `https://<site>/api/v1/mcp`), with an API key made with "May run workflows". The tools are the workflows
published to everyone, with no per-person limit and "Chats can run it" on; a call runs the workflow as the
key and waits up to a minute for its result.
