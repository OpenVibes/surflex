# Times, changes and alerts

Every app in this family answers questions about time the same way, so one sentence covers them all: **to see what happened, call `changes` with a time range such as `yesterday` or `last 7 days`.** The apps don't depend on each other; each carries its own copy of this page and of the small parser `timewords.py`.

## 1. Every record has its times

- Records people list carry `created_at` and `updated_at`, and `deleted_at` while they are in the trash. Times are stored in UTC and sent as ISO 8601 with an offset.
- The app's own time zone is the setting `<APP>_TZ` (a name such as `Europe/Berlin`, default `UTC`). It decides what `today` means and is the offset `changes` answers in.

## 2. Every list and search takes a time range

- `from`, `to` and `by`, all optional, the same words over REST and MCP. `by` is `created` (the default) or `updated`. Without them the answer is the one it always was.
- `from` and `to` take a date (`2026-12-25`), a date-time (`2026-12-25T13:05:00+05:30`; without an offset it is in the app's zone) or words: `today`, `yesterday`, `last 7 days`, `last 24 hours`, `this week`, `last week`, `this month`, `last month`.
- Words in `from` alone give both ends: `from=yesterday` is yesterday, not "since yesterday". A date or time in `from` alone means "since then".
- Both ends are included. A date in `to` means that whole day, a time that whole second. `last 7 days` is today and the six days before it; weeks start on Monday.
- What can't be read is a 400 whose sentence lists what works.
- A list keeps the paging it has. If it only has a limit, ask for the next part with an earlier `to`.

## 3. `changes`

`changes(from?, to?, kinds?, actor?, limit?, cursor?)` over MCP and `GET /api/v1/changes`: everything that was made, changed or deleted, newest first.

```json
{"changes": [{"id": 412, "at": "2026-12-25T13:05:00+05:30", "kind": "app.note.updated", "object": "note:7",
              "title": "Groceries", "actor": {"type": "me", "name": "Sam", "via": "web"}, "summary": "Changed the text"}],
 "next_cursor": "412"}
```

- `kind` is `<app>.<object>.<event>`. Events are `created`, `updated`, `deleted`, `restored`, and ones an app needs of its own (`build.failed`). In an app with a trash, `deleted` is the move to the trash and `purged` the end of it.
- `object` is `<object>:<id>`, or empty when a row isn't about one thing. `title` is the title at that moment. `summary` is one short sentence and may be empty.
- `actor.type` is `me` (a person, signed in), `agent` (an API key) or `app` (the app itself). `via` is `web`, `phone`, `api`, `mcp` or `system`. For rows from before the app kept this, it says what it can tell and leaves the rest empty.
- `kinds` filters by whole parts, with or without the app's name: `note`, `note.deleted`, `app.note`. Over REST they are separated by commas. `actor` is a type or a name.
- `limit` is 50 unless given, at most 200. `next_cursor` is null on the last page; pass it back as `cursor` with the same filters.
- An app may add fields to a row (`can_undo`), never leave one out.
- A caller sees only changes of things it may see. Another account's changes, or those outside a key's scope, are simply not there.

## 4. What was deleted stays known for 30 days

When something is deleted for good, its id, kind, title, the time and who did it stay in `changes` for 30 days, then they go as well. Where the title itself is what somebody wanted gone, a plain word stands in for it ("A mail").

## 5. Alerts, if you want them

- With `NOTIFY_URL` and `NOTIFY_KEY` set, the app posts a short alert for each change to `{NOTIFY_URL}/api/v1/alerts`. Without them nothing is sent and nothing is written.
- An alert is written in the same transaction as the change and sent in the background, so none is lost when the receiver is down. `kind`, `object` and `actor` are those of `changes`; `needs` is `agent` when somebody must act, else `info`; `fetch` names the app's own MCP tool that shows more.
- Only what the owner does can need an agent. The README lists the kinds.

## 6. Adding only

These apps have phones, Mac apps, browsers and scripts that are not updated together with the server. So:

- No field, tool, parameter or endpoint is removed, renamed or given another meaning. New ones are added beside the old.
- A request without the new parameters gets the same records in the same order as before. Old time formats stay as they are.
- Older tools that did part of this (`recent_activity`, `timeline`) keep working.
- The database only gains tables and columns, and the previous version of the app can still open it.
