# django-latepay

Statutory late-payment interest for overdue B2B invoices, inside Django.

A UK invoice for £10,000 due 1 March 2026 and still unpaid on 15 May
2026 is not a £10,000 problem: statutory interest and fixed
compensation make it **£10,341.50**. django-latepay computes that
number — and the line-by-line audit trail behind it — in your Django
admin, your templates, and a management command.

It is a thin Django layer over two deterministic engines:

- [`statutory-interest`](https://github.com/zoroabc2601-pixel/statutory-interest)
  accrues interest and fixed compensation for UK (Late Payment of
  Commercial Debts (Interest) Act 1998), EU-generic (Directive
  2011/7/EU) and DE (BGB §§286–288), with part-payment allocation
  and a per-segment audit trail citing the statute for every number.
- [`payterms`](https://github.com/zoroabc2601-pixel/payterms-py) derives the due
  date from payment terms — `"Net 30"`, `"2/10 net 30 EOM"`,
  `"15 MFI"` — over TARGET2/UK/US business-day calendars.

django-latepay itself does no arithmetic. Every number it shows comes
from the engines, so the audit trail stays checkable.

> **Not legal advice.** This is a calculation aid. It implements the
> arithmetic of the cited provisions for debts you have already
> determined are in scope; it does not decide whether a regime
> applies to a particular contract, when default began, or how a
> payment was appropriated.

## Install

```bash
pip install django-latepay
```

```python
INSTALLED_APPS = [
    # ...
    "django_latepay",
]
```

## Use it with your own invoice model

Add the mixin; point the accessors at your fields if they are not
named conventionally (`reference`, `principal`, `invoice_date`,
`payment_terms`, `due_date`, `jurisdiction`, and a `payments` related
manager with `date`/`amount` rows):

```python
from django_latepay.models import LatePayMixin

class Invoice(LatePayMixin, models.Model):
    reference = models.CharField(max_length=64, unique=True)
    jurisdiction = models.CharField(max_length=2, default="uk")
    principal = models.DecimalField(max_digits=14, decimal_places=2)
    invoice_date = models.DateField()
    payment_terms = models.CharField(max_length=120, blank=True)
    due_date = models.DateField(null=True, blank=True)
```

Then:

```python
claim = invoice.latepay_claim()            # as of today
claim.total_due                            # Decimal('10341.50')
claim.days_late                            # 75
claim.audit_trail                          # per-segment, statute-cited
invoice.latepay_is_overdue()
```

An explicit `due_date` always wins over `payment_terms`. With
neither, the claim raises instead of guessing — statutory interest
runs from the due date, so inventing one would invent the claim.

Django-shaped values are normalized at the bridge: `DateTimeField`
dates become their calendar date in the project `TIME_ZONE` (aware
datetimes) or their own date component (naive), `FloatField` money
becomes `Decimal` via `str()` so `10000.10` stays exact instead of
expanding to binary noise the engine rejects, and jurisdiction names
are case-insensitive. "Today" everywhere (claims, admin export,
report command) is `timezone.localdate()` — the project timezone's
date, not the server's.

## Or use the bundled models

`TrackedInvoice` + `InvoicePayment` (with migrations) cover projects
without an invoice model of their own:

```bash
python manage.py migrate
```

## Admin

Register the bundled admin, or mix `LatePayAdminMixin` into your own
invoice admin for due-date / days-late / total-due columns and the
**"Export late-payment claim summaries (JSON)"** action, which
downloads the claim file with full audit trails.

## Report command

```bash
python manage.py latepay_report                          # overdue, text
python manage.py latepay_report --as-of 2026-05-15 --format json
python manage.py latepay_report --jurisdiction de --format csv
python manage.py latepay_report --model billing.Invoice --all
```

## Templates

```django
{% load latepay_tags %}
{{ invoice|latepay_total_due }}   {# GBP 10341.50 #}
{{ invoice|latepay_days_late }}   {# 75 #}
```

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| `LATEPAY_DEFAULT_JURISDICTION` | `"uk"` | Rule pack when an invoice names none |
| `LATEPAY_CALENDAR` | `"UK"` | Calendar for terms-derived due dates (`TARGET2`/`UK`/`US`) |
| `LATEPAY_ROLL` | `"none"` | Roll convention for derived due dates; the default never moves a legal date silently |
| `LATEPAY_INCLUDE_FIXED_COMPENSATION` | `True` | Whether fixed compensation crystallizes when interest starts |

Setting values are normalized (`"UK"`/`"uk"` both work where the
table shows either case) and invalid values raise
`ImproperlyConfigured` naming the setting, instead of failing deep
inside an engine. The CSV report neutralizes spreadsheet formula
injection in user-controlled references (`=2+5` exports as text), and
`latepay_report` rejects an unknown `--jurisdiction` or a `--model`
without `LatePayMixin` up front instead of printing an empty or
all-errors report.

## Development

```bash
pip install "Django>=4.2,<6.0" statutory-interest payterms
PYTHONPATH=src:. python -m django test tests --settings=tests.settings
```

(With sibling checkouts of the two engines instead of installed
packages, put their `src/` directories on `PYTHONPATH` too.)

## License

MIT. See `LICENSE`.
