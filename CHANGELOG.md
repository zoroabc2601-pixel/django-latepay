# Changelog

## 0.1.1 — unreleased

Hardening audit (36 tests, up from 22; verified on Django 5.2):

- Bridge normalization for real invoice models: `DateTimeField`
  values become calendar dates (aware datetimes in the project
  `TIME_ZONE`), `FloatField` money becomes exact `Decimal` via
  `str()`, jurisdiction names are case-insensitive, and a `None`
  reference falls back to `number`/`pk` instead of rendering "None".
- "Today" is `timezone.localdate()` in claims, the admin export and
  `latepay_report` (project timezone, not server date);
  `services.summarize` resolves it once per batch.
- Settings are normalized and validated: invalid
  `LATEPAY_DEFAULT_JURISDICTION`/`LATEPAY_CALENDAR`/`LATEPAY_ROLL`
  raise `ImproperlyConfigured` naming the setting.
- `latepay_report`: `--jurisdiction` is case-insensitive and
  validated, a `--model` without `LatePayMixin` (or without a
  jurisdiction field when filtering) fails with a clear
  `CommandError`, and CSV cells are neutralized against spreadsheet
  formula injection from user-controlled references.
- Django dependency capped at `<6.0` to match the tested/classified
  4.2–5.2 range.

## 0.1.0 — unreleased

First release.

- `LatePayMixin` for existing invoice models: `latepay_claim()`,
  `latepay_is_overdue()`, `latepay_days_late()`, `latepay_total_due()`.
- Bundled `TrackedInvoice` and `InvoicePayment` models with migrations.
- Due dates: explicit date wins; otherwise derived from payment terms
  by `payterms`. No due date and no terms raises rather than guessing.
- Claims computed by `statutory-interest` (UK/EU/DE) with the
  per-segment audit trail carried into every output.
- Admin: due-date/days-late/total-due columns and a JSON claim-file
  export action (`LatePayAdminMixin` + bundled `TrackedInvoiceAdmin`).
- `latepay_report` management command: text/JSON/CSV, `--as-of`,
  `--jurisdiction`, `--model`, `--all`.
- Template filters `latepay_total_due`, `latepay_days_late` and the
  `latepay_claim` tag.
- Settings: `LATEPAY_DEFAULT_JURISDICTION`, `LATEPAY_CALENDAR`,
  `LATEPAY_ROLL`, `LATEPAY_INCLUDE_FIXED_COMPENSATION`.
