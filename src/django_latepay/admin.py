"""Admin integration: claim columns and a JSON claim-file export.

The export action produces the per-invoice claim summaries (with the
engines' audit trails) as a downloadable JSON file — the evidence
pack an accountant or solicitor checks line by line.
"""

from __future__ import annotations

import json

from django.contrib import admin, messages
from django.http import HttpResponse
from django.utils import timezone

from .models import InvoicePayment, TrackedInvoice


class LatePayAdminMixin:
    """Adds late-payment columns + claim export to an invoice admin.

    Works on any model using
    :class:`~django_latepay.models.LatePayMixin`. Columns compute as
    of today; for bulk reporting over many invoices prefer the
    ``latepay_report`` management command.
    """

    @admin.display(description="Due date")
    def latepay_due(self, obj):
        try:
            due, _source = obj.latepay_resolved_due_date()
        except Exception:
            return "—"
        return due

    @admin.display(description="Days late")
    def latepay_days(self, obj):
        try:
            return obj.latepay_days_late()
        except Exception:
            return "—"

    @admin.display(description="Total due")
    def latepay_due_amount(self, obj):
        try:
            claim = obj.latepay_claim()
        except Exception:
            return "—"
        return f"{claim.currency} {claim.total_due}"

    @admin.action(description="Export late-payment claim summaries (JSON)")
    def export_latepay_claims(self, request, queryset):
        as_of = timezone.localdate()
        summaries = []
        errors = []
        for obj in queryset:
            try:
                summaries.append(obj.latepay_claim(as_of=as_of).to_dict())
            except Exception as exc:  # keep exporting the rest
                errors.append(f"{obj}: {exc}")
        payload = {
            "generated_on": as_of.isoformat(),
            "claims": summaries,
            "errors": errors,
            "notice": "Calculation aid, not legal advice.",
        }
        response = HttpResponse(
            json.dumps(payload, indent=2), content_type="application/json"
        )
        response["Content-Disposition"] = (
            f'attachment; filename="latepay-claims-{as_of.isoformat()}.json"'
        )
        if errors:
            self.message_user(
                request,
                f"{len(errors)} invoice(s) could not be computed; see the "
                "export's errors list.",
                level=messages.WARNING,
            )
        return response


class InvoicePaymentInline(admin.TabularInline):
    model = InvoicePayment
    extra = 0


@admin.register(TrackedInvoice)
class TrackedInvoiceAdmin(LatePayAdminMixin, admin.ModelAdmin):
    list_display = (
        "reference",
        "jurisdiction",
        "principal",
        "invoice_date",
        "latepay_due",
        "latepay_days",
        "latepay_due_amount",
    )
    list_filter = ("jurisdiction",)
    search_fields = ("reference",)
    inlines = (InvoicePaymentInline,)
    actions = ("export_latepay_claims",)
