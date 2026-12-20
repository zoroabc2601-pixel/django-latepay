"""``latepay_report`` — per-invoice late-payment claim summaries.

Examples::

    python manage.py latepay_report
    python manage.py latepay_report --as-of 2026-05-15 --format json
    python manage.py latepay_report --jurisdiction de --format csv
    python manage.py latepay_report --model billing.Invoice --all

By default only overdue invoices (money still due after the due
date) are reported. ``--all`` includes not-yet-due and settled ones.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import date

from django.apps import apps
from django.core.exceptions import FieldDoesNotExist
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from django_latepay.conf import JURISDICTIONS


def _csv_cell(value):
    """Neutralize spreadsheet formula injection in CSV cells.

    References are user-controlled text; a reference like ``=2+5``
    must open as text in Excel/Sheets, not execute as a formula.
    """
    if isinstance(value, str) and value.lstrip(" \t\r")[:1] in (
        "=", "+", "-", "@",
    ):
        return "'" + value
    return value


class Command(BaseCommand):
    help = "Report statutory late-payment claims per invoice."

    def add_arguments(self, parser):
        parser.add_argument(
            "--as-of",
            dest="as_of",
            default=None,
            help="Compute claims as of this date (YYYY-MM-DD). Default: today.",
        )
        parser.add_argument(
            "--format",
            dest="format",
            choices=("text", "json", "csv"),
            default="text",
            help="Output format. Default: text.",
        )
        parser.add_argument(
            "--jurisdiction",
            dest="jurisdiction",
            default=None,
            help="Only report invoices in this jurisdiction (uk, eu, de).",
        )
        parser.add_argument(
            "--model",
            dest="model",
            default="django_latepay.TrackedInvoice",
            help="Invoice model as app_label.ModelName. The model must use "
            "LatePayMixin. Default: django_latepay.TrackedInvoice.",
        )
        parser.add_argument(
            "--all",
            dest="all",
            action="store_true",
            help="Include invoices that are not overdue.",
        )

    def handle(self, *args, **options):
        as_of = self._parse_as_of(options["as_of"])
        model = self._load_model(options["model"])
        if not hasattr(model, "latepay_claim"):
            raise CommandError(
                f"{options['model']} does not use LatePayMixin "
                "(no latepay_claim method)"
            )
        queryset = model.objects.all()
        if options["jurisdiction"]:
            jurisdiction = options["jurisdiction"].strip().lower()
            if jurisdiction not in JURISDICTIONS:
                raise CommandError(
                    "--jurisdiction must be one of "
                    f"{', '.join(JURISDICTIONS)}, got {options['jurisdiction']!r}"
                )
            try:
                model._meta.get_field("jurisdiction")
            except FieldDoesNotExist as exc:
                raise CommandError(
                    f"{options['model']} has no jurisdiction field to "
                    "filter on; drop --jurisdiction"
                ) from exc
            queryset = queryset.filter(jurisdiction=jurisdiction)

        claims = []
        errors = []
        for invoice in queryset:
            try:
                claim = invoice.latepay_claim(as_of=as_of)
            except Exception as exc:
                errors.append({"invoice": str(invoice), "error": str(exc)})
                continue
            if options["all"] or claim.is_overdue:
                claims.append(claim)

        output = self._render(claims, errors, as_of, options["format"])
        self.stdout.write(output)
        if errors and options["format"] == "text":
            for err in errors:
                self.stderr.write(f"skipped {err['invoice']}: {err['error']}")

    # -- helpers ---------------------------------------------------
    def _parse_as_of(self, raw):
        if not raw:
            return timezone.localdate()
        try:
            return date.fromisoformat(raw)
        except ValueError as exc:
            raise CommandError(f"--as-of must be YYYY-MM-DD, got {raw!r}") from exc

    def _load_model(self, label):
        try:
            app_label, model_name = label.split(".")
        except ValueError as exc:
            raise CommandError(
                f"--model must look like app_label.ModelName, got {label!r}"
            ) from exc
        try:
            return apps.get_model(app_label, model_name)
        except LookupError as exc:
            raise CommandError(f"model not found: {label}") from exc

    def _render(self, claims, errors, as_of, fmt):
        if fmt == "json":
            return json.dumps(
                {
                    "as_of": as_of.isoformat(),
                    "claims": [c.to_dict() for c in claims],
                    "errors": errors,
                    "notice": "Calculation aid, not legal advice.",
                },
                indent=2,
            )
        if fmt == "csv":
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(
                [
                    "reference",
                    "jurisdiction",
                    "currency",
                    "principal",
                    "due_date",
                    "days_late",
                    "interest",
                    "fixed_compensation",
                    "total_paid",
                    "total_due",
                ]
            )
            for c in claims:
                writer.writerow(
                    [
                        _csv_cell(c.reference),
                        _csv_cell(c.jurisdiction),
                        _csv_cell(c.currency),
                        c.principal,
                        c.due_date.isoformat(),
                        c.days_late,
                        c.interest,
                        c.fixed_compensation,
                        c.total_paid,
                        c.total_due,
                    ]
                )
            return buffer.getvalue().rstrip("\n")
        # text
        if not claims:
            return f"No overdue invoices as of {as_of.isoformat()}."
        lines = [f"Late-payment claims as of {as_of.isoformat()}", ""]
        grand = {}
        for c in claims:
            lines.append(
                f"{c.reference} [{c.jurisdiction}] due {c.due_date} "
                f"({c.due_date_source}), {c.days_late} days late"
            )
            lines.append(
                f"  principal {c.currency} {c.principal} · interest "
                f"{c.interest} · fixed compensation {c.fixed_compensation} "
                f"· paid {c.total_paid} · TOTAL DUE {c.total_due}"
            )
            grand[c.currency] = grand.get(c.currency, 0) + c.total_due
        lines.append("")
        for currency, total in sorted(grand.items()):
            lines.append(f"Total due ({currency}): {total}")
        lines.append("Calculation aid, not legal advice.")
        return "\n".join(lines)
