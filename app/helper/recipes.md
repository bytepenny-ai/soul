# Recipes (the helper searches these; each "## " section is one recipe)

## Read a Slack channel and alert when a message matches
Use case: watch a channel, and if a message mentions a word (urgent, down, refund), post an alert or open a ticket.
Workflow:
```json
{"steps": [
  {"id": "read", "use": "slack.read_messages", "connection": "<slack account>", "with": {"channel": "C0123ABCD", "limit": 50}},
  {"id": "alert", "use": "slack.post_message", "connection": "<slack account>", "for_each": "{{ steps.read.output.value }}",
   "when": {"value": "{{ item.text }}", "op": "contains", "to": "urgent"},
   "with": {"channel": "#oncall", "text": "Urgent message: {{ item.text }}"}}
]}
```
Trigger: schedule every 15 minutes (`*/15 * * * *`). To see only new messages, pass `oldest` (a Unix time) or keep
the schedule short. The channel id comes from slack.list_channels.

## Go over all Slack channels and summarise them with AI
Use case: a daily digest of what happened in every channel.
```json
{"steps": [
  {"id": "channels", "use": "slack.list_channels", "connection": "<slack account>", "with": {"limit": 50}},
  {"id": "read", "use": "slack.read_messages", "connection": "<slack account>", "for_each": "{{ steps.channels.output.value }}",
   "when": {"value": "{{ item.is_member }}", "op": "is_true"}, "with": {"channel": "{{ item.id }}", "limit": 30}},
  {"id": "digest", "use": "agent.run", "with": {"model": "<route>", "task": "Write a short daily digest, channel by channel, of these Slack messages: {{ steps.read.output }}"}},
  {"id": "send", "use": "slack.post_message", "connection": "<slack account>", "with": {"channel": "#digest", "text": "{{ steps.digest.output.answer }}"}}
]}
```
Trigger: schedule `0 8 * * 1-5`. The bot reads only channels it was invited to (is_member).

## Watch every Slack channel for a word
Use case: go over all channels the bot is in, read their latest messages, and alert on the ones that match.
```json
{"steps": [
  {"id": "channels", "use": "slack.list_channels", "connection": "<slack account>", "with": {"limit": 200}},
  {"id": "read", "use": "slack.read_messages", "connection": "<slack account>", "for_each": "{{ steps.channels.output.value }}",
   "when": {"value": "{{ item.is_member }}", "op": "is_true"}, "with": {"channel": "{{ item.id }}", "limit": 50}},
  {"id": "alert", "use": "slack.post_message", "connection": "<slack account>", "for_each": {"$flatten": "{{ steps.read.output }}"},
   "when": {"value": "{{ item.text }}", "op": "contains", "to": "urgent"},
   "with": {"channel": "#oncall", "text": "Urgent: {{ item.text }}"}}
]}
```
`read` gives one list of messages per channel; `$flatten` makes them one list, so `alert` sees each message as
`{{ item }}`. Trigger: schedule `*/15 * * * *`; to see only new messages, pass `oldest` (a Unix time).

## A daily digest from news sources
Use case: every morning, gather new posts on a topic from Hacker News, dev.to, Stack Overflow, a forum or RSS feeds
(Reddit, Lobsters, news sites), and have AI pick the best and write a digest. None of these needs an account.
```json
{"steps": [
  {"id": "hn", "use": "hackernews.search", "with": {"query": "local LLM", "limit": 20}},
  {"id": "devto", "use": "devto.latest_articles", "with": {"tag": "llm", "limit": 20}},
  {"id": "lobsters", "use": "rss.read_feed", "with": {"url": "https://lobste.rs/t/ai.rss"}},
  {"id": "digest", "use": "agent.run", "with": {"model": "<route>",
   "task": "Pick the 5 most interesting posts about local LLMs from these lists and write a short digest with each title, one sentence and its link.\nHacker News: {{ steps.hn.output.value }}\ndev.to: {{ steps.devto.output.value }}\nLobsters: {{ steps.lobsters.output.value }}"}}
], "output": {"digest": "{{ steps.digest.output.answer }}"}}
```
The AI step only sees what its task includes: put each source's result in it. Trigger: schedule `0 8 * * 1-5`.
Add a last step to send the digest (Slack, email, Teams) when there's an account for it.

## Turn new emails into tickets
Use case: emails to support@ become Zendesk (or Freshdesk) tickets.
Trigger: poll every 5 minutes `{"use": "google.gmail_search", "with": {"query": "to:support@acme.co.il is:unread"}, "items_path": "messages", "id_field": "id"}`.
```json
{"steps": [
  {"id": "mail", "use": "google.gmail_get", "connection": "<google account>", "with": {"id": "{{ input.item.id }}"}},
  {"id": "ticket", "use": "zendesk.create_ticket", "connection": "<zendesk account>",
   "with": {"subject": "{{ steps.mail.output.body.snippet }}", "text": "{{ steps.mail.output.body.snippet }}", "requester_email": "support@acme.co.il"}}
]}
```

## Sort new tickets with AI and act on the answer
Use case: decide per ticket whether it's billing, a bug or other, and route it.
```json
{"steps": [
  {"id": "ticket", "use": "zendesk.get_ticket", "connection": "<zendesk account>", "with": {"id": "{{ input.item.id }}"}},
  {"id": "classify", "use": "agent.run", "with": {"model": "<route>", "task": "Answer with one word, billing, bug or other, for this ticket: {{ steps.ticket.output.value.subject }} {{ steps.ticket.output.value.description }}"}},
  {"id": "bug", "use": "jira.create_issue", "connection": "<jira account>",
   "when": {"value": "{{ steps.classify.output.answer }}", "op": "contains", "to": "bug"},
   "with": {"project": "SUP", "summary": "{{ steps.ticket.output.value.subject }}"}},
  {"id": "billing", "use": "slack.post_message", "connection": "<slack account>",
   "when": {"value": "{{ steps.classify.output.answer }}", "op": "contains", "to": "billing"},
   "with": {"channel": "#billing", "text": "Billing ticket {{ input.item.id }}: {{ steps.ticket.output.value.subject }}"}}
]}
```
Trigger: poll `zendesk.search` with `{"query": "status:new"}`, items_path "", id_field "id".

## A webhook from a form or another system
Use case: a website form or a system posts JSON to Soul, and Soul acts on it.
Trigger: webhook `{"input": {}}`. Soul shows the address once; paste it in the other system. Its JSON is `{{ input.body }}`.
```json
{"steps": [
  {"id": "contact", "use": "hubspot.create_contact", "connection": "<hubspot account>",
   "with": {"properties": {"email": "{{ input.body.email }}", "firstname": "{{ input.body.name }}"}}},
  {"id": "tell", "use": "slack.post_message", "connection": "<slack account>", "with": {"channel": "#sales", "text": "New lead: {{ input.body.name }} ({{ input.body.email }})"}}
]}
```

## Add rows to a Google Sheet
Use case: log orders, leads or tickets to a spreadsheet.
```json
{"steps": [
  {"id": "orders", "use": "shopify.list_orders", "connection": "<shopify account>", "with": {"status": "any", "limit": 50}},
  {"id": "log", "use": "google.sheets_append", "connection": "<google account>", "for_each": "{{ steps.orders.output.value }}",
   "with": {"spreadsheet_id": "<sheet id>", "range": "Orders!A1", "rows": [["{{ item.name }}", "{{ item.total_price }}", "{{ item.created_at }}"]]}}
]}
```
The sheet id is the long part of the sheet's address between /d/ and /edit.

## Israeli invoicing: issue an invoice in Morning (Green Invoice) when a deal closes
Use case: a won deal or a paid order becomes a tax invoice; Morning asks the Tax Authority for the allocation number.
```json
{"steps": [
  {"id": "invoice", "use": "morning.create_document", "connection": "<morning account>",
   "with": {"type": 305, "client": {"name": "{{ input.body.company }}", "taxId": "{{ input.body.tax_id }}", "emails": ["{{ input.body.email }}"], "add": true},
            "income": [{"description": "{{ input.body.description }}", "quantity": 1, "price": "{{ input.body.amount }}", "currency": "ILS", "vatType": 0}]}},
  {"id": "tell", "use": "slack.post_message", "connection": "<slack account>",
   "with": {"channel": "#finance", "text": "Invoice {{ steps.invoice.output.value.number }}: {{ steps.invoice.output.value.url }}"}}
]}
```
Types: 305 tax invoice, 320 tax invoice/receipt, 400 receipt, 330 credit. Trigger: a webhook from the CRM.

## Israeli ERP: create a sales order in Priority
Use case: an order from a shop or a form becomes a Priority sales order.
```json
{"steps": [
  {"id": "customer", "use": "priority.find_customer", "connection": "<priority account>", "with": {"filter": "WTAXNUM eq '{{ input.body.tax_id }}'"}},
  {"id": "order", "use": "priority.create_order", "connection": "<priority account>",
   "when": {"value": "{{ steps.customer.output.value }}", "op": "not_empty"},
   "with": {"customer": "{{ steps.customer.output.value.0.CUSTNAME }}", "items": "{{ input.body.items }}"}}
]}
```
Items look like `[{"PARTNAME": "P-1", "TQUANT": 2}]`. Add a step for when the customer isn't found (when: is_empty).

## Allocation number for an invoice from another system
Use case: an ERP without built-in allocation numbers asks the Tax Authority directly (israel_invoices).
```json
{"steps": [
  {"id": "number", "use": "israel_invoices.request_number", "connection": "<tax authority account>",
   "when": {"value": "{{ input.body.amount_before_vat }}", "op": "greater_than", "to": 5000},
   "with": {"invoice_id": "{{ input.body.id }}", "invoice_type": 305, "vat_number": 123456789, "user_name": "soul",
            "invoice_reference_number": "{{ input.body.number }}", "customer_vat_number": "{{ input.body.customer_vat }}",
            "invoice_date": "{{ input.body.date }}", "invoice_issuance_date": "{{ input.body.date }}",
            "accounting_software_number": 0, "amount_before_discount": "{{ input.body.amount_before_vat }}",
            "payment_amount": "{{ input.body.amount_before_vat }}", "vat_amount": "{{ input.body.vat }}",
            "payment_amount_including_vat": "{{ input.body.total }}"}}
]}
```
From June 2026 invoices above NIS 5,000 before VAT need a number.

## Summarise a web page
Use case: read any page (a site, an article, a docs page) and get a short summary. web.read_page gives the page's
readable text, without scripts, menus or footers, so the AI step stays short and cheap; http.request would give the raw
HTML, far longer. For a feed, use rss.read_feed; for a JSON API, http.request.
```json
{"steps": [
  {"id": "page", "use": "web.read_page", "with": {"url": "https://example.com/about"}},
  {"id": "summary", "use": "agent.run", "with": {"model": "<route>", "task": "Summarise this page in 5 short bullet points. Title: {{ steps.page.output.value.title }}. Text: {{ steps.page.output.value.text }}"}}
]}
```
Output: {"summary": "{{ steps.summary.output.answer }}"}. To summarise a different page each run, make the url asked each
run ("{{ input.url }}").

## Call any API that has no connector
Use case: a service Soul has no connector for, or an internal system.
```json
{"steps": [
  {"id": "fetch", "use": "http.request", "with": {"method": "GET", "url": "https://api.example.com/items?since={{ input.since }}"}},
  {"id": "tell", "use": "slack.post_message", "connection": "<slack account>",
   "when": {"value": "{{ steps.fetch.output.body.items }}", "op": "not_empty"},
   "with": {"channel": "#ops", "text": "{{ steps.fetch.output.body.items }}"}}
]}
```
http.request sends no login; for a service that needs one, ask an admin to add a connector.

## A weekly report from a CRM or helpdesk
Use case: every Monday, count or summarise items and send the report by email or Teams.
```json
{"steps": [
  {"id": "open", "use": "jira.search", "connection": "<jira account>", "with": {"jql": "project = SUP AND status != Done", "limit": 100}},
  {"id": "report", "use": "agent.run", "with": {"model": "<route>", "task": "Write a short weekly report of these open issues, grouped by priority: {{ steps.open.output.value }}"}},
  {"id": "mail", "use": "google.gmail_send", "connection": "<google account>", "with": {"to": "team@acme.co.il", "subject": "Weekly open issues", "text": "{{ steps.report.output.answer }}"}}
]}
```
Trigger: schedule `0 9 * * 1`.

## Split a result into branches and merge them back
Use case: one result, several jobs at the same time (summarise and translate a page, check two services), then one
step that uses them all. Branches save time: the AI steps run together instead of one after another.
```json
{"steps": [
  {"id": "page", "use": "web.read_page", "with": {"url": "https://example.com/news"}},
  {"id": "summary", "use": "agent.run", "after": ["page"], "with": {"model": "<route>", "task": "Summarise in 5 bullet points: {{ steps.page.output.value.text }}"}},
  {"id": "post", "use": "slack.post_message", "connection": "<slack account>", "after": ["summary"], "with": {"channel": "#news", "text": "{{ steps.summary.output.answer }}"}},
  {"id": "translate", "use": "agent.run", "after": ["page"], "with": {"model": "<route>", "task": "Translate to French: {{ steps.page.output.value.text }}"}},
  {"id": "report", "use": "agent.run", "after": ["summary", "translate"], "with": {"model": "<route>", "task": "Write one short report from the summary ({{ steps.summary.output.answer }}) and the French text ({{ steps.translate.output.answer }})"}}
]}
```
summary and translate run at the same time; post goes on in its own branch; report waits for both. To go on with
whichever finishes first, give report "merge": "first". On the split step, "branches": {"at_once": 2} limits how many
run together (AI routes have rate limits).

## Do something only once, by remembering it
Use case: a system may send the same thing twice (a form submitted again, an order sent twice) and the workflow must
act only the first time. It keeps a mark in the key-value store: read it first, act only if it is not there, then
save it. The same pattern remembers the last item handled, or keeps a small record for each customer
(`kv.set` with an object as `value`, `kv.get` to read it back).
Trigger: webhook `{"input": {}}`.
```json
{"steps": [
  {"id": "seen", "use": "kv.get", "with": {"namespace": "orders", "key": "order-{{ input.body.id }}"}},
  {"id": "tell", "use": "slack.post_message", "connection": "<slack account>",
   "when": {"value": "{{ steps.seen.output.found }}", "op": "is_false"},
   "with": {"channel": "#orders", "text": "New order {{ input.body.id }} from {{ input.body.customer }}"}},
  {"id": "mark", "use": "kv.set", "after": ["tell"],
   "when": {"value": "{{ steps.seen.output.found }}", "op": "is_false"},
   "with": {"namespace": "orders", "key": "order-{{ input.body.id }}", "value": {"told": true}}}
]}
```
Output: {"already_handled": "{{ steps.seen.output.found }}"}.

