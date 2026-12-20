# Contributing

Thanks for helping keep late-payment math honest.

## Ground rules

- **No arithmetic in this package.** Interest, compensation,
  allocation, and due-date derivation belong to the
  `statutory-interest` and `payterms` engines, where conformance
  vectors pin them. A change here that computes a number instead of
  asking an engine will be sent back.
- **Never guess a due date.** Missing due date + missing terms is an
  error, by design. Do not add defaults that invent legal facts.
- **Tests required.** Every change ships with tests; engine
  pass-through tests must keep proving django-latepay's numbers equal
  a direct engine call.
- **Migrations are forever.** Never edit a released migration; add a
  new one. Destructive migrations need a major version bump.

## AI assistance

AI assistance is welcome here and must be disclosed in the PR
description (tool name and what it produced). Every line is reviewed
by a human maintainer before merge, and the test suite must pass in
CI. Undisclosed AI-generated changes are closed without review.

## Running tests

```bash
pip install "Django>=4.2" statutory-interest payterms
python -m django test tests --settings=tests.settings
```

## Good first issues

- A `latepay_claim` admin detail view rendering the audit trail as a
  table.
- A CSV import command for `TrackedInvoice`.
- Translations of the admin strings (UK/EU/DE audiences).
