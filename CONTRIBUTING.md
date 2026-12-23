# Contributing

Start by running the [ten-place example and tests](README.md). Pick one behavior you can demonstrate or one explanation that would have helped you run it. Check existing work before starting a patch; a clear question or reproducible discrepancy is useful without a pull request.

A good report includes the code revision, Python/SQLite/OS versions, shortest synthetic sequence of inputs, expected receipt or state, and what actually happened. For example: which grant was sealed, which event arrived late, did free capacity change, and was the repeated receipt identical? Do not attach live SQLite files, private paths, contact information, credentials or payment data.

For a change, explain the user problem, keep the scope narrow, add a failing-then-passing regression where practical, run the documented suite and say what you could not test. Preserve stable receipt and idempotency semantics. Use one PR per coherent fix, not one PR per file. Disclose material AI assistance; independent machine reruns are not external human audits.

[Possible first investigations](docs/next-questions.md) are questions, not reserved assignments. Please avoid duplicate reports, automated outreach, unverified support badges and activity for its own sake.
