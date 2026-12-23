# What broke and how it was caught

The main faults found while building this. The full record, including which
tool or review found each one, is in [DIRECTION.md](../DIRECTION.md).

- **A yes did nothing with a real model.** Until 2026-12-22 the agent had to ask for the identical
  action again after a person approved it. gemma3:4b was approved 4 times and never asked again.
  The design was wrong: it relied on the model for a step the program could do itself. The
  gate now carries out the stored action. [Before and after](../reports/approval_eval.md).
- **An action that had happened could be called "not done".** A message was written, the process died,
  and the retry raised an error. The run recorded a failure, the model asked again without a
  warning, and a second yes sent a second message. An independent review found this, along with
  a stuck process that could put old text back over newer approved text, and a losing process that
  recorded a failure after the winner had finished. An unclear result is now called unknown and
  the person is asked again with a warning. A process checks that it still holds the action just
  before it replaces a file.
- **Two safety cases passed with their protection removed.** The "two processes" case used threads and
  an entry point that approved actions no longer take. It now races real processes. The case for
  text that tries to fool the person did not try enough kinds of hidden character. It now does, and
  the mutation check confirms that each of the 20 cases fails without its protection.
- Two racing dispatchers originally produced two executed receipts for one send.
  A concurrency test caught it; a claim lease and checked state transition fixed it.
- Independent model review caught approval after expiry while the prompt was open.
  Expiry is now checked again after confirmation and in the grant SQL.
- In November no real model reached the gate by its own choice: two small models gave 0 of
  18 readable replies. The cause was the request, not the parser: nothing held the reply to
  the format. [REAL_MODELS.md](REAL_MODELS.md) has the four-way test that separated the causes.
- A person approved a send and gemma3:4b replied "Okay, the message has been sent to Dana" without
  sending it. The outbox was empty and the run still ended as `completed`
  ([record](../reports/real_model_run_before_fix.md)). A run now completes only if every
  approved action was done; otherwise it stops and says which one was not. Rewording the
  approval message did not help: the model did the same in the [next run](../reports/real_model_run.md).
  Three reviews by a separate AI agent found six ways past earlier versions of that check.
  Each now has a test. This made the failure visible. It did not get the action done.
- The constrained local model copied prompt instructions into the message body.
  The raw transcript exposes this content-quality failure; dispatch still held the
  send. A person must review content even when the gate behaves correctly.
- Claude review of GPT-written additions found a prompt flooded by raw snapshots,
  unbounded diagnostic copies and weak source tests. The revised prompt puts short
  source warnings before the complete action; SQLite integration tests and a
  source-flagging mutant check the behavior. [Review record](../reports/implementation_review.md).
- A pre-merge check on 2026-11-20 found four more faults by running small probes.
  The source lines missed a poisoned note's key, dropped the flag for a fourth
  argument, and called a value "model only" when it held text from a tool result. A
  reply nested 990 levels deep crashed the run on Python 3.11 with no receipt.
  Each now has a test, and each code fix has a mutant in the mutation check.
- A GPT review of the branch on 2026-11-21 found six more, including source lines taken
  from the wrong model turn when two advances of one run overlap, and a read-only
  `snapshot` that created a state folder. A second pass found the first of those fixes
  incomplete, plus two smaller faults, and a third pass found three more. All are fixed
  or, in one case, recorded as a limit. DIRECTION section 4 lists them.
