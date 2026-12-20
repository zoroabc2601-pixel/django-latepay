"""Models: a mixin for your invoice model, plus ready-made models.

Two ways in:

1. **Your own invoice model** — inherit :class:`LatePayMixin` and
   point its ``latepay_*`` accessors at your fields (defaults read
   conventional attribute names). No tables are added.
2. **The bundled models** — :class:`TrackedInvoice` and
   :class:`InvoicePayment` give a project with no invoice model of
   its own a working starting point, with migrations.

Either way the arithmetic lives in
:mod:`django_latepay.services`; models only gather inputs.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional

from django.core.exceptions import ValidationError
from django.db import models

from . import conf, services

JURISDICTION_CHOICES = [
    ("uk", "United Kingdom (Late Payment Act 1998)"),
    ("eu", "EU generic (Directive 2011/7/EU)"),
    ("de", "Germany (BGB §§286–288)"),
]


class LatePayMixin:
    """Late-payment claim behaviour for an invoice-like model.

    Override the ``latepay_*`` accessors when your field names differ
    from the conventions below (``reference``/``number``, ``principal``
    /``amount``, ``invoice_date``/``issued_on``, ``payment_terms``,
    ``due_date``, ``jurisdiction``, and a ``payments`` related manager
    whose rows carry ``date`` and ``amount``).
    """

    # -- accessors -------------------------------------------------
    def latepay_reference(self) -> str:
        for attr in ("reference", "number"):
            value = getattr(self, attr, None)
            if value is not None and str(value).strip():
                return str(value)
        return str(self.pk)

    def latepay_jurisdiction(self) -> str:
        value = getattr(self, "jurisdiction", None)
        if value is not None and str(value).strip():
            return str(value).strip().lower()
        return conf.default_jurisdiction()

    def latepay_principal(self) -> Decimal:
        value = getattr(self, "principal", getattr(self, "amount", None))
        if value is None:
            raise AttributeError(
                "LatePayMixin needs a principal/amount attribute or a "
                "latepay_principal() override"
            )
        # FloatField principals normalize via str(), not Decimal(float).
        return services.as_money(value, field="principal")

    def latepay_invoice_date(self) -> date:
        value = getattr(self, "invoice_date", getattr(self, "issued_on", None))
        if value is None:
            raise AttributeError(
                "LatePayMixin needs an invoice_date/issued_on attribute or "
                "a latepay_invoice_date() override"
            )
        # DateTimeField values become their local calendar date.
        return services.as_date(value, field="invoice_date")

    def latepay_payment_terms(self) -> str:
        return getattr(self, "payment_terms", "") or ""

    def latepay_due_date(self) -> Optional[date]:
        value = getattr(self, "due_date", None)
        return None if value is None else services.as_date(value, field="due_date")

    def latepay_payments(self) -> list:
        payments = getattr(self, "payments", None)
        if payments is None:
            return []
        rows = payments.all() if hasattr(payments, "all") else payments
        return [
            (
                services.as_date(row.date, field="payment date"),
                services.as_money(row.amount, field="payment amount"),
            )
            for row in rows
        ]

    # -- claims ----------------------------------------------------
    def latepay_resolved_due_date(self):
        """``(due_date, source)`` — explicit date wins over terms."""
        return services.resolve_due_date(
            invoice_date=self.latepay_invoice_date(),
            payment_terms=self.latepay_payment_terms(),
            due_date=self.latepay_due_date(),
        )

    def latepay_claim(self, *, as_of: Optional[date] = None) -> services.ClaimSummary:
        return services.compute_claim(
            reference=self.latepay_reference(),
            jurisdiction=self.latepay_jurisdiction(),
            principal=self.latepay_principal(),
            invoice_date=self.latepay_invoice_date(),
            payment_terms=self.latepay_payment_terms(),
            due_date=self.latepay_due_date(),
            payments=self.latepay_payments(),
            as_of=as_of,
        )

    def latepay_is_overdue(self, *, as_of: Optional[date] = None) -> bool:
        return self.latepay_claim(as_of=as_of).is_overdue

    def latepay_days_late(self, *, as_of: Optional[date] = None) -> int:
        return self.latepay_claim(as_of=as_of).days_late

    def latepay_total_due(self, *, as_of: Optional[date] = None) -> Decimal:
        return self.latepay_claim(as_of=as_of).total_due


class LatePayInvoice(LatePayMixin, models.Model):
    """Abstract invoice carrying the fields a statutory claim needs."""

    reference = models.CharField(max_length=64, unique=True)
    jurisdiction = models.CharField(
        max_length=2, choices=JURISDICTION_CHOICES, default="uk"
    )
    principal = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        help_text="Invoice amount the claim accrues on (incl. VAT where the "
        "applicable law so provides).",
    )
    invoice_date = models.DateField()
    payment_terms = models.CharField(
        max_length=120,
        blank=True,
        help_text='e.g. "Net 30", "2/10 net 30 EOM". Used to derive the '
        "due date when no explicit due date is set.",
    )
    due_date = models.DateField(
        null=True,
        blank=True,
        help_text="Explicit due date. Always wins over payment terms.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ["due_date", "reference"]

    def __str__(self) -> str:
        return f"{self.reference} ({self.jurisdiction})"

    def clean(self) -> None:
        super().clean()
        if self.principal is not None and self.principal <= 0:
            raise ValidationError({"principal": "Principal must be greater than zero."})
        if not self.due_date and not (self.payment_terms or "").strip():
            raise ValidationError(
                "Set an explicit due date or payment terms — a statutory "
                "claim needs a due date and this app will not guess one."
            )
        if self.payment_terms and self.invoice_date:
            # Surface unparseable terms at save time, not at claim time.
            from payterms import PaytermsError, parse_terms

            try:
                parse_terms(self.payment_terms)
            except PaytermsError as exc:
                raise ValidationError({"payment_terms": str(exc)}) from exc


class TrackedInvoice(LatePayInvoice):
    """Concrete invoice model for projects without one of their own."""

    class Meta:
        ordering = ["due_date", "reference"]
        verbose_name = "tracked invoice"
        verbose_name_plural = "tracked invoices"


class InvoicePayment(models.Model):
    """A part-payment toward a :class:`TrackedInvoice`."""

    invoice = models.ForeignKey(
        TrackedInvoice, on_delete=models.CASCADE, related_name="payments"
    )
    date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date", "id"]

    def __str__(self) -> str:
        return f"{self.amount} on {self.date} toward {self.invoice.reference}"

    def clean(self) -> None:
        super().clean()
        if self.amount is not None and self.amount <= 0:
            raise ValidationError({"amount": "Payment amount must be greater than zero."})
