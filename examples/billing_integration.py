"""Worked example: django-latepay on a project's own invoice model.

Drop this shape into a billing app: the mixin supplies the claim
methods, the admin mixin supplies the columns and the JSON export,
and `latepay_report --model billing.Invoice` works unchanged.
"""

from django.contrib import admin
from django.db import models

from django_latepay.admin import LatePayAdminMixin
from django_latepay.models import LatePayMixin


class Invoice(LatePayMixin, models.Model):
    reference = models.CharField(max_length=64, unique=True)
    jurisdiction = models.CharField(max_length=2, default="uk")
    principal = models.DecimalField(max_digits=14, decimal_places=2)
    invoice_date = models.DateField()
    payment_terms = models.CharField(max_length=120, blank=True)
    due_date = models.DateField(null=True, blank=True)

    class Meta:
        app_label = "billing"


class Payment(models.Model):
    invoice = models.ForeignKey(
        Invoice, on_delete=models.CASCADE, related_name="payments"
    )
    date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        app_label = "billing"


@admin.register(Invoice)
class InvoiceAdmin(LatePayAdminMixin, admin.ModelAdmin):
    list_display = ("reference", "principal", "latepay_due", "latepay_due_amount")
    actions = ("export_latepay_claims",)


def chase_list(as_of=None):
    """Invoices worth chasing today, worst first."""
    claims = [inv.latepay_claim(as_of=as_of) for inv in Invoice.objects.all()]
    overdue = [c for c in claims if c.is_overdue]
    return sorted(overdue, key=lambda c: c.total_due, reverse=True)
