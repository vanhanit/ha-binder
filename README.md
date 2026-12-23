# Binder for Home Assistant

[Binder](https://github.com/vanhanit/binder) keeps a family's records in markdown and git. This integration brings what needs attention into Home Assistant, and lets automations write records.

## What you get

| Entity | What it shows |
|---|---|
| Calendar, one for each space | Everything with a date |
| To-do list, one for each space | Reminders up to 400 days ahead. Completing one marks it done. New items become `reminder` records when the token may write |
| Sensors: cost this month, this year, running contracts per month | In the currency that the token's person has chosen in Binder. What is in others is in the attribute `other_currencies` of the last two. Nothing is converted |
| Sensor: office days this year | Of the token's person |
| Sensors: estimated household credit and commuting deduction | In euro. Of the token's person, over every space the token reads. Disabled until you enable them |
| Sensors: next due, overdue, waiting jobs | |
| Binary sensor: connected | Whether the latest poll succeeded |

Reminders are read every 5 minutes, calendars every 15 and sums every hour. Nothing is written to Binder unless you or your automation asks.

It needs Binder with API **1.9.0** or newer and Home Assistant 2026.3 or newer. Setup says so when Binder is too old.

## Install

1. In HACS, open the menu, choose **Custom repositories**, add `https://github.com/vanhanit/ha-binder` as an **Integration**.
2. Download **Binder** and restart Home Assistant.
3. Make a token (below), then add the integration under **Settings, Devices & services, Add integration, Binder**.

## The token

In Binder, open **Settings, Connections** and make a token. Give only the spaces Home Assistant needs, each with the smallest access that does what you want:

| Access | Works |
|---|---|
| Read | All entities and `query_records` |
| Propose | Also `add_entry`, `log_office_day`, `log_odometer` and `add_expense`, which become proposals that you approve in Binder |
| Write | Also adding entries directly, adding and completing reminders, and `upload_file` |

The token acts for you: office days, expenses and tax figures are yours. Two weeks before it ends, a notice under **Settings, System, Repairs** tells you to make a new one. When it has ended or is revoked, Home Assistant asks for a new one.

**Address**: the one where you open Binder, such as `https://binder.example.com`. Plain `http` is accepted only for addresses inside the home network, with a warning, because the token is then not encrypted.

**Spaces**: choose which of the token's spaces to use. Change them, the address or the token with **Reconfigure**.

## Actions

All take `config_entry_id` when there is more than one Binder, and `space` (name or id) when more than one space is chosen. They give response data.

| Action | What it does |
|---|---|
| `binder.add_entry` | An entry of any type with entries: `type`, `date`, `fields` |
| `binder.log_office_day` | `date`, `workplace`, `way`, `cost`, `currency`, `note`. Once per date unless `skip_existing: false` |
| `binder.log_odometer` | `asset` (id of the car's document, the last part of its address), `km`, `date`, `note`. Once per car and date unless `skip_existing: false`. Needs Binder 0.3 |
| `binder.add_expense` | `amount`, `currency`, `date`, `category`, `shop`, `note`. With `skip_existing: true`, not again with the same date, category, shop and note |
| `binder.upload_file` | `path`, `folder`. Needs write access |
| `binder.query_records` | `types`, `from`, `to`, `filters`, `group_by`, `sum`, `sort_by`, `limit`, `cursor`, `spaces` |

The writing ones answer with `result`: `added`, `proposed` or `skipped`. A proposed entry gets a file of its own for the month, so it can be approved whatever else changes meanwhile.

`upload_file` reads only paths that Home Assistant allows: the media folders and `allowlist_external_dirs`. It cannot give the file instructions that make a job, because Binder lets only a person make jobs: what an AI is told to do must not come from a program. Make the job in Binder.

With the odometer once a week, Binder knows about when the next service is due:

```yaml
triggers:
  - trigger: time
    at: "20:00:00"
    weekday: sun
conditions:
  - condition: numeric_state
    entity_id: sensor.car_odometer
    above: 0
actions:
  - action: binder.log_odometer
    data:
      space: Home
      asset: 0195daf0-0000-7000-8000-0000000000ca
      km: "{{ states('sensor.car_odometer') }}"
```

```yaml
- action: binder.query_records
  data:
    types: [expense]
    from: "2026-01-01"
    group_by: [category]
    sum: [amount]
    limit: 0
  response_variable: costs
```

```yaml
- action: binder.upload_file
  data:
    space: Home
    path: /media/scans/receipt.pdf
```

## Events

`binder_reminder_due` is fired when something is due or late, once per thing and day, also over restarts. Its data has `title`, `kind`, `date`, `days`, `person`, `space`, `space_id`, `document_id`, `reminder_id` and `config_entry_id`.

```yaml
triggers:
  - trigger: event
    event_type: binder_reminder_due
actions:
  - action: notify.notify
    data:
      message: "{{ trigger.event.data.title }} ({{ trigger.event.data.date }})"
```

## Blueprints

| Blueprint | Import |
|---|---|
| Log an office day after some hours in the office zone | [import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fvanhanit%2Fha-binder%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fbinder%2Foffice_day.yaml) |
| Store last month's electricity cost as an expense | [import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fvanhanit%2Fha-binder%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fbinder%2Felectricity_cost.yaml) |

The office timer starts again if Home Assistant restarts. The electricity blueprint reads the month before at the first change of a new month, so it misses the month if Home Assistant restarts between midnight and that change. In that case run `binder.add_expense` by hand.

## Remove

Remove Binder under **Settings, Devices & services**, then remove it in HACS and restart. In Binder, end the connection under **Settings, Connections**. Records that were added stay.

## For developers

`openapi/binder-v1.yaml` is a copy of Binder's specification. `scripts/generate_client.py` generates TypedDict models with a pinned `datamodel-code-generator`, and the method and path of each operation; CI checks that they are up to date. A generated client (such as `openapi-python-client`) was not used because it brings its own HTTP client and packages that could clash with those of Home Assistant. Models that are only types need nothing at runtime, and `client.py`, a thin layer, sends requests with Home Assistant's aiohttp session, so the manifest has no requirements.

```sh
python3.14 -m venv venv && . venv/bin/activate
pip install -r requirements_test.txt
pytest
```
