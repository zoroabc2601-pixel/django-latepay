"""Template tags: ``{% load latepay_tags %}``.

``{{ invoice|latepay_total_due }}`` renders the total due as of
today; ``{{ invoice|latepay_days_late }}`` the days late. Both return
an empty string when the claim cannot be computed (for example an
invoice with no due date and no terms) so templates never 500 on a
half-filled record.
"""

from django import template

register = template.Library()


@register.filter
def latepay_total_due(invoice):
    try:
        claim = invoice.latepay_claim()
    except Exception:
        return ""
    return f"{claim.currency} {claim.total_due}"


@register.filter
def latepay_days_late(invoice):
    try:
        return invoice.latepay_days_late()
    except Exception:
        return ""


@register.simple_tag
def latepay_claim(invoice):
    """Return the full ClaimSummary for use in a template."""
    try:
        return invoice.latepay_claim()
    except Exception:
        return None
