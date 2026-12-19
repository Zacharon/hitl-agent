# Receipt-compatible CLI rollback

Use this procedure to return to the previous CLI on a home with chained receipts.
Keep the upgraded database and its entire home in place. Never run an unmodified
`c5ce8c4` client on that home. Its unfiltered export includes stored prompts and
its writer omits chain hashes. Restoring an earlier database would lose later work.

## Prepare before switching

From the reviewed release checkout, with Python 3.11+ and Git history containing
`c5ce8c4a31142c041993a750742c4defb8f2c9bf`, run the following command. Choose
a new file outside the home, in a directory controlled by the operator.

```sh
python -B scripts/rehearse_rollback.py --output /absolute/path/fallback.pyz
```

The script reads the old package from local Git, including its CLI and command
handlers. It keeps the reviewed release's `hitl_agent/store.py`, `chain.py` and
`human.py` together for narrow reads, chained writes and prompt capture. It tests
the exact launcher against disposable homes before saving it. The raw old client
only runs in that rehearsal. Keep the printed SHA-256 separately. If the rehearsal
fails, stay on the current version. No database downgrade is supported.

## Switch and return

1. Stop all clients, including background writers. Keep a consistent private
   backup of the **entire** quiescent home including any SQLite side files,
   pending state and outbox. Retain the current release checkout for verification.
2. From that checkout, run `python -m hitl_agent --home HOME verify-receipts --json`,
   replacing HOME everywhere with the same absolute home directory. If the
   database has receipts from before the chain, add `--legacy N` with the number
   in your earlier records, and set `HITL_LEGACY_RECEIPTS=N` for the launcher
   below. Never copy N from a failed check. Record
   `head`, `checked` and `legacy_unchained` separately. Stop on any error or
   discrepancy with earlier records. Never discard or rehash a broken tail.
3. Confirm the launcher's SHA-256 against the recorded value. Use
   `python -I /absolute/path/fallback.pyz --home HOME receipts --json`.
   Check the last entry hash against the recorded head and confirm that no row
   includes a prompt field. Run the verifier again. The head and counts must
   still match before any writes. Both versions can expose summary and detail
   fields, so keep all output private.
4. While rolled back, use only that launcher with the same explicit `--home HOME`
   prefix for normal commands. It checks the chain before dispatch. Approval
   remains interactive and human-only. Do not replay a pending action to test it.
   The original release's read-only verifier remains available.
5. To return, stop fallback clients and run the verifier again. Compare the
   original head with the entry hash at the original chained position, after
   legacy rows. Check that the legacy count is unchanged and the chained count
   has not decreased. Preserve any new head and count. Resume the reviewed
   release against the same home. On a mismatch, keep writers stopped, preserve
   both copies and reconcile the evidence before proceeding.

This rolls back the command interface only. If the problem is in a retained
module, leave writers stopped for a forward repair. The launcher cannot prevent
someone from independently starting an incompatible client.
