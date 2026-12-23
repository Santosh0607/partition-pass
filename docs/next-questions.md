# Good next experiments

These are proposals, not a list of existing tickets or claims of completed work. Check for ongoing work before starting.

1. **Make the offline timeline legible.** Show B's two admitted places separately from coordinator-confirmed spend zero while disconnected. Distinguish a missing edge from a verified zero. A gap and a repeated close must not appear as releases.
2. **Challenge the model in a bounded search.** If a token oracle already covers example traces, extend it rather than duplicate it. Document a finite alphabet, capacities 1–3, depth, number of schedules checked and exclusions. A deliberate double-return or reopened grant must fail under the same checker. Finite exploration is not a proof.
3. **Reproduce on a second real platform.** Identify the first failure or skip; say which versions and OS actually ran. Linux /proc checks and the subprocess pipe driver are not generic Windows support. Don't label an untested platform supported.
4. **Interleave two grants at the same desk.** Pause after one event on grant A, sync B, restart the same desk and resume A. Check both prefixes and stable receipts, and show that neither replay moves the other grant's balance.
