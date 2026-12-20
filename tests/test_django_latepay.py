"""Tests for django-latepay.

The engines (statutory-interest, payterms) carry their own conformance
suites; these tests pin the Django bridge: due-date derivation, claim
pass-through (numbers must equal a direct engine call), model/admin/
command behaviour, and refusal to guess a due date.
"""

import io
import json
from datetime import date, datetime, timezone as dt_timezone
from unittest import mock
from decimal import Decimal

from django.contrib import admin
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.template import Context, Template
from django.core.exceptions import ImproperlyConfigured
from django.test import (
    RequestFactory,
    SimpleTestCase,
    TestCase,
    override_settings,
)
from django.utils import timezone

from django_latepay import conf, services
from django_latepay.admin import TrackedInvoiceAdmin
from django_latepay.models import InvoicePayment, LatePayMixin, TrackedInvoice

UK_EXAMPLE = dict(
    reference="INV-1",
    jurisdiction="uk",
    principal=Decimal("10000.00"),
    invoice_date=date(2026, 2, 1),
    due_date=date(2026, 3, 1),
    as_of=date(2026, 5, 15),
)


class ResolveDueDateTests(SimpleTestCase):
    def test_explicit_due_date_wins_over_terms(self):
        due, source = services.resolve_due_date(
            invoice_date=date(2026, 3, 12),
            payment_terms="Net 90",
            due_date=date(2026, 4, 1),
        )
        self.assertEqual(due, date(2026, 4, 1))
        self.assertEqual(source, "explicit")

    def test_terms_derivation_matches_payterms(self):
        due, source = services.resolve_due_date(
            invoice_date=date(2026, 3, 12),
            payment_terms="2/10 net 30 EOM",
            calendar="TARGET2",
            roll="modified-following",
        )
        self.assertEqual(due, date(2026, 4, 30))
        self.assertEqual(source, "terms:2/10 net 30 EOM")

    def test_no_due_date_and_no_terms_refuses_to_guess(self):
        with self.assertRaises(ValueError):
            services.resolve_due_date(invoice_date=date(2026, 3, 12))


class ComputeClaimTests(SimpleTestCase):
    def test_uk_example_matches_engine_docstring(self):
        claim = services.compute_claim(**UK_EXAMPLE)
        self.assertEqual(claim.interest, Decimal("241.50"))
        self.assertEqual(claim.total_due, Decimal("10341.50"))
        self.assertEqual(claim.fixed_compensation, Decimal("100.00"))
        self.assertTrue(claim.is_overdue)

    def test_numbers_equal_direct_engine_call(self):
        from statutory_interest import PartPayment, calculate

        payments = [(date(2026, 4, 1), Decimal("4000.00"))]
        claim = services.compute_claim(payments=payments, **UK_EXAMPLE)
        direct = calculate(
            jurisdiction="uk",
            principal=Decimal("10000.00"),
            due_date=date(2026, 3, 1),
            end_date=date(2026, 5, 15),
            payments=[PartPayment(date(2026, 4, 1), Decimal("4000.00"))],
        )
        self.assertEqual(claim.interest, direct.interest)
        self.assertEqual(claim.total_due, direct.total_due)
        self.assertEqual(claim.principal_outstanding, direct.principal_outstanding)

    def test_audit_trail_segments_sum_to_interest(self):
        claim = services.compute_claim(
            payments=[(date(2026, 4, 1), Decimal("4000.00"))], **UK_EXAMPLE
        )
        segment_total = sum(
            Decimal(seg["interest"]) for seg in claim.audit_trail
        )
        self.assertEqual(segment_total, claim.interest)
        self.assertTrue(all(seg["citation"] for seg in claim.audit_trail))

    def test_not_yet_due_is_not_overdue(self):
        claim = services.compute_claim(
            **{**UK_EXAMPLE, "as_of": date(2026, 2, 20)}
        )
        self.assertEqual(claim.days_late, 0)
        self.assertEqual(claim.interest, Decimal("0.00"))
        self.assertFalse(claim.is_overdue)

    def test_settled_invoice_is_not_overdue(self):
        claim = services.compute_claim(
            payments=[(date(2026, 3, 1), Decimal("10000.00"))], **UK_EXAMPLE
        )
        self.assertEqual(claim.total_due, Decimal("0.00"))
        self.assertFalse(claim.is_overdue)

    def test_de_jurisdiction_uses_euro_and_costs_first(self):
        claim = services.compute_claim(
            **{**UK_EXAMPLE, "jurisdiction": "de", "reference": "RE-1"}
        )
        self.assertEqual(claim.currency, "EUR")
        self.assertEqual(claim.fixed_compensation, Decimal("40.00"))
        self.assertGreater(claim.interest, Decimal("0"))


class ModelTests(TestCase):
    def make_invoice(self, **kwargs):
        defaults = dict(
            reference="INV-100",
            jurisdiction="uk",
            principal=Decimal("10000.00"),
            invoice_date=date(2026, 2, 1),
            due_date=date(2026, 3, 1),
        )
        defaults.update(kwargs)
        return TrackedInvoice.objects.create(**defaults)

    def test_claim_from_model(self):
        invoice = self.make_invoice()
        claim = invoice.latepay_claim(as_of=date(2026, 5, 15))
        self.assertEqual(claim.total_due, Decimal("10341.50"))
        self.assertTrue(invoice.latepay_is_overdue(as_of=date(2026, 5, 15)))

    def test_terms_derive_due_date_on_model(self):
        invoice = self.make_invoice(
            reference="INV-101",
            due_date=None,
            payment_terms="Net 30",
            invoice_date=date(2026, 3, 12),
        )
        due, source = invoice.latepay_resolved_due_date()
        self.assertEqual(due, date(2026, 4, 11))
        self.assertTrue(source.startswith("terms:"))

    def test_part_payments_flow_into_claim(self):
        invoice = self.make_invoice()
        InvoicePayment.objects.create(
            invoice=invoice, date=date(2026, 4, 1), amount=Decimal("4000.00")
        )
        claim = invoice.latepay_claim(as_of=date(2026, 5, 15))
        self.assertEqual(claim.total_paid, Decimal("4000.00"))
        self.assertLess(claim.total_due, Decimal("10341.50"))

    def test_clean_requires_due_date_or_terms(self):
        invoice = TrackedInvoice(
            reference="INV-102",
            principal=Decimal("10.00"),
            invoice_date=date(2026, 3, 12),
        )
        with self.assertRaises(ValidationError):
            invoice.full_clean()

    def test_clean_rejects_unparseable_terms(self):
        invoice = TrackedInvoice(
            reference="INV-103",
            principal=Decimal("10.00"),
            invoice_date=date(2026, 3, 12),
            payment_terms="whenever you feel like it",
        )
        with self.assertRaises(ValidationError):
            invoice.full_clean()

    def test_clean_rejects_non_positive_principal(self):
        invoice = TrackedInvoice(
            reference="INV-104",
            principal=Decimal("0.00"),
            invoice_date=date(2026, 3, 12),
            due_date=date(2026, 4, 12),
        )
        with self.assertRaises(ValidationError):
            invoice.full_clean()


class AdminTests(TestCase):
    def test_export_action_returns_json_claim_file(self):
        invoice = TrackedInvoice.objects.create(
            reference="INV-200",
            jurisdiction="uk",
            principal=Decimal("10000.00"),
            invoice_date=date(2026, 2, 1),
            due_date=date(2026, 3, 1),
        )
        model_admin = TrackedInvoiceAdmin(TrackedInvoice, admin.site)
        request = RequestFactory().post("/admin/")
        request.user = type("U", (), {"is_staff": True})()
        response = model_admin.export_latepay_claims(
            request, TrackedInvoice.objects.filter(pk=invoice.pk)
        )
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertIn("attachment", response["Content-Disposition"])
        payload = json.loads(response.content)
        self.assertEqual(payload["claims"][0]["reference"], "INV-200")
        self.assertIn("audit_trail", payload["claims"][0])
        self.assertEqual(payload["errors"], [])


class CommandTests(TestCase):
    def setUp(self):
        TrackedInvoice.objects.create(
            reference="INV-300",
            jurisdiction="uk",
            principal=Decimal("10000.00"),
            invoice_date=date(2026, 2, 1),
            due_date=date(2026, 3, 1),
        )
        TrackedInvoice.objects.create(
            reference="INV-301",
            jurisdiction="uk",
            principal=Decimal("500.00"),
            invoice_date=date(2026, 5, 1),
            due_date=date(2026, 6, 1),
        )

    def run_command(self, **kwargs):
        out = io.StringIO()
        call_command("latepay_report", stdout=out, **kwargs)
        return out.getvalue()

    def test_json_report_lists_only_overdue_by_default(self):
        output = self.run_command(as_of="2026-05-15", format="json")
        payload = json.loads(output)
        references = [c["reference"] for c in payload["claims"]]
        self.assertEqual(references, ["INV-300"])
        self.assertEqual(payload["claims"][0]["total_due"], "10341.50")

    def test_all_flag_includes_not_yet_due(self):
        output = self.run_command(as_of="2026-05-15", format="json", all=True)
        payload = json.loads(output)
        self.assertEqual(len(payload["claims"]), 2)

    def test_csv_report_has_header_and_row(self):
        output = self.run_command(as_of="2026-05-15", format="csv")
        lines = output.strip().splitlines()
        self.assertTrue(lines[0].startswith("reference,jurisdiction"))
        self.assertIn("INV-300", lines[1])

    def test_text_report_shows_total(self):
        output = self.run_command(as_of="2026-05-15", format="text")
        self.assertIn("INV-300", output)
        self.assertIn("TOTAL DUE 10341.50", output)

    def test_bad_as_of_date_errors(self):
        from django.core.management.base import CommandError

        with self.assertRaises(CommandError):
            self.run_command(as_of="15-05-2026")


class TemplateTagTests(TestCase):
    def test_filters_render_claim(self):
        invoice = TrackedInvoice.objects.create(
            reference="INV-400",
            jurisdiction="uk",
            principal=Decimal("10000.00"),
            invoice_date=date(2026, 2, 1),
            due_date=date(2026, 3, 1),
        )
        template = Template(
            "{% load latepay_tags %}{{ inv|latepay_total_due }}"
        )
        rendered = template.render(Context({"inv": invoice}))
        self.assertTrue(rendered.startswith("GBP "))


class BridgeNormalizationTests(SimpleTestCase):
    """Real invoice models use DateTimeField/FloatField; the bridge
    normalizes Django-shaped values instead of crashing in the engines
    (which rightly reject floats and datetimes)."""

    def test_services_normalize_datetime_and_float_inputs(self):
        claim = services.compute_claim(
            reference="INV-DT",
            jurisdiction=" UK ",
            principal=10000.10,
            invoice_date=datetime(2026, 2, 1, 9, 30),
            due_date=datetime(2026, 3, 1, 23, 59),
            payments=[(datetime(2026, 4, 1, 12, 0), 4000.10)],
            as_of=datetime(2026, 5, 15, 12, 0),
        )
        self.assertEqual(claim.principal, Decimal("10000.10"))
        self.assertEqual(claim.due_date, date(2026, 3, 1))
        self.assertEqual(claim.as_of, date(2026, 5, 15))
        self.assertEqual(claim.total_paid, Decimal("4000.10"))

    @override_settings(TIME_ZONE="Asia/Kolkata", USE_TZ=True)
    def test_aware_datetime_uses_local_date(self):
        # 20:00 UTC on 1 March is already 2 March in Kolkata; the legal
        # due date is the local calendar date, not the UTC date.
        due, _source = services.resolve_due_date(
            invoice_date=date(2026, 2, 1),
            due_date=datetime(2026, 3, 1, 20, 0, tzinfo=dt_timezone.utc),
        )
        self.assertEqual(due, date(2026, 3, 2))

    def test_terms_derivation_accepts_datetime_invoice_date(self):
        due, source = services.resolve_due_date(
            invoice_date=datetime(2026, 3, 12, 10, 0),
            payment_terms="Net 30",
        )
        self.assertEqual(due, date(2026, 4, 11))
        self.assertEqual(source, "terms:Net 30")

    def test_mixin_accessors_normalize_and_fall_back(self):
        class Invoice(LatePayMixin):
            reference = None
            number = "NUM-9"
            pk = 7
            principal = 10000.10
            invoice_date = datetime(2026, 2, 1, 9, 30)
            due_date = datetime(2026, 3, 1, 23, 59)
            jurisdiction = " UK "
            payments = [
                type(
                    "P",
                    (),
                    {"date": datetime(2026, 4, 1), "amount": 4000.10},
                )()
            ]

        invoice = Invoice()
        self.assertEqual(invoice.latepay_reference(), "NUM-9")
        self.assertEqual(invoice.latepay_jurisdiction(), "uk")
        self.assertEqual(invoice.latepay_principal(), Decimal("10000.10"))
        claim = invoice.latepay_claim(as_of=date(2026, 5, 15))
        self.assertEqual(claim.total_paid, Decimal("4000.10"))
        self.assertGreater(claim.total_due, Decimal("0"))

    def test_default_as_of_is_timezone_local_today(self):
        with mock.patch.object(
            services.timezone, "localdate", return_value=date(2026, 5, 15)
        ):
            claim = services.compute_claim(
                reference="INV-TZ",
                jurisdiction="uk",
                principal=Decimal("10000.00"),
                invoice_date=date(2026, 2, 1),
                due_date=date(2026, 3, 1),
            )
        self.assertEqual(claim.as_of, date(2026, 5, 15))
        self.assertEqual(claim.total_due, Decimal("10341.50"))


class ConfNormalizationTests(SimpleTestCase):
    @override_settings(
        LATEPAY_DEFAULT_JURISDICTION="UK",
        LATEPAY_CALENDAR="uk",
        LATEPAY_ROLL="NONE",
    )
    def test_settings_are_normalized(self):
        self.assertEqual(conf.default_jurisdiction(), "uk")
        self.assertEqual(conf.calendar(), "UK")
        self.assertEqual(conf.roll(), "none")

    @override_settings(LATEPAY_CALENDAR="XX")
    def test_invalid_calendar_is_a_configuration_error(self):
        with self.assertRaises(ImproperlyConfigured):
            conf.calendar()

    @override_settings(LATEPAY_DEFAULT_JURISDICTION="fr")
    def test_invalid_jurisdiction_is_a_configuration_error(self):
        with self.assertRaises(ImproperlyConfigured):
            conf.default_jurisdiction()


class CommandHardeningTests(TestCase):
    def setUp(self):
        TrackedInvoice.objects.create(
            reference="=2+5",
            jurisdiction="uk",
            principal=Decimal("10000.00"),
            invoice_date=date(2026, 2, 1),
            due_date=date(2026, 3, 1),
        )

    def run_command(self, **kwargs):
        out = io.StringIO()
        call_command("latepay_report", stdout=out, **kwargs)
        return out.getvalue()

    def test_csv_reference_cannot_inject_a_spreadsheet_formula(self):
        output = self.run_command(as_of="2026-05-15", format="csv")
        row = output.strip().splitlines()[1]
        self.assertTrue(row.startswith("'=2+5,"), row)

    def test_jurisdiction_filter_is_case_insensitive(self):
        output = self.run_command(
            as_of="2026-05-15", format="json", jurisdiction="UK"
        )
        self.assertEqual(len(json.loads(output)["claims"]), 1)

    def test_invalid_jurisdiction_errors_instead_of_empty_report(self):
        from django.core.management.base import CommandError

        with self.assertRaises(CommandError):
            self.run_command(as_of="2026-05-15", jurisdiction="xx")

    def test_model_without_latepay_mixin_errors_clearly(self):
        from django.core.management.base import CommandError

        with self.assertRaises(CommandError):
            self.run_command(as_of="2026-05-15", model="auth.User")

    def test_jurisdiction_filter_on_model_without_field_errors(self):
        from django.core.management.base import CommandError

        # auth.Group has no jurisdiction field (and no mixin): the
        # command must fail with CommandError, not a FieldError trace.
        with self.assertRaises(CommandError):
            self.run_command(
                as_of="2026-05-15", model="auth.Group", jurisdiction="uk"
            )

    def test_default_as_of_is_timezone_local_today(self):
        from django_latepay.management.commands.latepay_report import Command

        self.assertEqual(Command()._parse_as_of(None), timezone.localdate())
