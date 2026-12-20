"""django-latepay — statutory late-payment interest inside Django.

Computes UK/EU/DE statutory interest and fixed compensation on overdue
B2B invoices, in Django admin and management commands, powered by the
``statutory-interest`` engine with due dates derived from payment terms
by ``payterms``.

This package is a calculation aid, not legal advice. It implements the
arithmetic of the cited provisions for debts the caller has already
determined are in scope; it does not decide whether a regime applies
to a particular contract.
"""

__version__ = "0.1.1"

__all__ = ["__version__"]
