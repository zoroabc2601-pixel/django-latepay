"""The bridge between Django-shaped invoice data and the two engines.

``payterms`` derives the due date from payment terms;
``statutory_interest`` accrues interest and fixed compensation from
that date. This module is deliberately thin: every number in a
:class:`ClaimSummary` comes from the engines, never from arithmetic
re-implemented here, so the audit trail a court or accountant checks
is the engines' own.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Iterable, Optional, Sequence, Tuple, Union

from django.utils import timezone
from statutory_interest import PartPayment, calculate

from . import conf

PaymentLike = Tuple[date, Decimal]

DateLike = Union[date, datetime, str]
MoneyLike = Union[Decimal, int, float, str]


def as_date(value: DateLike, *, field: str = "date") -> date:
    """Normalize a Django-shaped date value to a plain ``date``.

    Real invoice models often use ``DateTimeField`` where the engines
    require a calendar date. An aware datetime converts to its date in
    the project's ``TIME_ZONE`` (the legal calendar date), a naive one
    to its own date component, and an ISO string is parsed.
    """
    if isinstance(value, datetime):
        if timezone.is_aware(value):
            return timezone.localdate(value)
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError as exc:
            raise ValueError(
                f"{field} must be an ISO date (YYYY-MM-DD), got {value!r}"
            ) from exc
    raise TypeError(
        f"{field} must be a date, datetime, or ISO date string, "
        f"not {type(value).__name__}"
    )


def as_money(value: MoneyLike, *, field: str = "amount") -> Decimal:
    """Normalize a money value to ``Decimal`` without float noise.

    A ``FloatField`` principal of ``10000.10`` must become
    ``Decimal("10000.1")``, not the binary expansion
    ``Decimal(10000.10)`` produces (which the engine rightly rejects
    as sub-cent). Booleans are rejected: they are never money.
    """
    if isinstance(value, bool):
        raise TypeError(f"{field} must be a money amount, not a bool")
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, (int, str)):
        return Decimal(value)
    raise TypeError(
        f"{field} must be a Decimal, int, float, or str, "
        f"not {type(value).__name__}"
    )


@dataclass(frozen=True)
class ClaimSummary:
    """One invoice's late-payment position as of a given date.

    Money fields are exact to the cent. ``audit_trail`` is the
    statutory-interest engine's segment list, serialized: each entry
    carries the rate applied, its legal citation, and the segment
    interest, and the segments sum to ``interest``.
    """

    reference: str
    jurisdiction: str
    currency: str
    principal: Decimal
    due_date: date
    due_date_source: str  # "explicit" or "terms:<terms text>"
    as_of: date
    days_late: int
    interest: Decimal
    fixed_compensation: Decimal
    principal_outstanding: Decimal
    total_paid: Decimal
    total_due: Decimal
    audit_trail: list = field(default_factory=list)

    @property
    def is_overdue(self) -> bool:
        return self.days_late > 0 and self.total_due > 0

    def to_dict(self) -> dict:
        return {
            "reference": self.reference,
            "jurisdiction": self.jurisdiction,
            "currency": self.currency,
            "principal": str(self.principal),
            "due_date": self.due_date.isoformat(),
            "due_date_source": self.due_date_source,
            "as_of": self.as_of.isoformat(),
            "days_late": self.days_late,
            "interest": str(self.interest),
            "fixed_compensation": str(self.fixed_compensation),
            "principal_outstanding": str(self.principal_outstanding),
            "total_paid": str(self.total_paid),
            "total_due": str(self.total_due),
            "is_overdue": self.is_overdue,
            "audit_trail": self.audit_trail,
        }


def resolve_due_date(
    *,
    invoice_date: date,
    payment_terms: str = "",
    due_date: Optional[date] = None,
    calendar: Optional[str] = None,
    roll: Optional[str] = None,
) -> Tuple[date, str]:
    """Return ``(due_date, source)`` for an invoice.

    An explicit ``due_date`` always wins — it is a legal fact recorded
    on the invoice. Otherwise the date is derived from
    ``payment_terms`` by payterms. With neither, this raises
    ``ValueError`` rather than guessing: statutory interest runs from
    the due date, so inventing one would invent the claim.
    """
    invoice_date = as_date(invoice_date, field="invoice_date")
    if due_date is not None:
        return as_date(due_date, field="due_date"), "explicit"
    terms = (payment_terms or "").strip()
    if not terms:
        raise ValueError(
            "invoice has neither an explicit due_date nor payment_terms; "
            "refusing to guess a due date for a statutory claim"
        )
    from payterms import due_date as payterms_due_date

    result = payterms_due_date(
        terms,
        invoice_date.isoformat(),
        calendar=calendar or conf.calendar(),
        roll=roll or conf.roll(),
    )
    return date.fromisoformat(result.due_date), f"terms:{terms}"


def compute_claim(
    *,
    reference: str,
    jurisdiction: str,
    principal: Decimal,
    invoice_date: date,
    payment_terms: str = "",
    due_date: Optional[date] = None,
    payments: Sequence[PaymentLike] = (),
    as_of: Optional[date] = None,
    calendar: Optional[str] = None,
    roll: Optional[str] = None,
    include_fixed_compensation: Optional[bool] = None,
) -> ClaimSummary:
    """Compute the late-payment claim for one invoice.

    ``payments`` are ``(date, amount)`` part-payments; the engine
    allocates each one (interest-first for UK/EU, costs-first for DE
    per BGB §367(1)) and records the allocation in the audit trail.
    ``as_of`` defaults to today in the project's ``TIME_ZONE``
    (``django.utils.timezone.localdate``), not the server's date.
    Datetime/float inputs from ``DateTimeField``/``FloatField`` models
    are normalized at this boundary; see :func:`as_date`/:func:`as_money`.
    """
    as_of = as_date(as_of, field="as_of") if as_of is not None else timezone.localdate()
    principal = as_money(principal, field="principal")
    jurisdiction = str(jurisdiction).strip().lower()
    resolved_due, source = resolve_due_date(
        invoice_date=invoice_date,
        payment_terms=payment_terms,
        due_date=due_date,
        calendar=calendar,
        roll=roll,
    )
    result = calculate(
        jurisdiction=jurisdiction,
        principal=principal,
        due_date=resolved_due,
        end_date=as_of,
        payments=[
            PartPayment(
                as_date(d, field="payment date"),
                as_money(amount, field="payment amount"),
            )
            for d, amount in payments
        ],
        include_fixed_compensation=(
            conf.include_fixed_compensation()
            if include_fixed_compensation is None
            else include_fixed_compensation
        ),
    )
    audit = [seg.to_dict() for seg in result.audit_trail]
    return ClaimSummary(
        reference=reference,
        jurisdiction=result.jurisdiction,
        currency=result.currency,
        principal=result.principal,
        due_date=result.due_date,
        due_date_source=source,
        as_of=result.end_date,
        days_late=result.days_late,
        interest=result.interest,
        fixed_compensation=result.fixed_compensation,
        principal_outstanding=result.principal_outstanding,
        total_paid=result.total_paid,
        total_due=result.total_due,
        audit_trail=audit,
    )


def summarize(invoices: Iterable, *, as_of: Optional[date] = None) -> list:
    """Claim summaries for an iterable of invoice-like objects.

    Each object must provide ``latepay_claim(as_of=...)`` — the
    :class:`~django_latepay.models.LatePayMixin` contract — so this
    works for the bundled models and for a project's own invoice
    model alike.
    """
    # Resolve "today" once so a batch straddling midnight in the
    # project timezone still reports a single as-of date.
    resolved = (
        as_date(as_of, field="as_of") if as_of is not None else timezone.localdate()
    )
    return [invoice.latepay_claim(as_of=resolved) for invoice in invoices]
