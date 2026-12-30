"""One grading contract for writers and editors, using the supplied validator vocabulary."""

from taskgen.validation import ALLOWED_OPERATORS, ALLOWED_TABLES

GRADING_GUIDELINES = """\
GRADER
- Grade the required facts and decisions at each destination. Every durable outcome
  needs a check. Every check must follow from the instruction or a rule it asks to apply.
- The grader contains only criteria, a list of 3 to 6 entries. Each needs a unique nonempty
  name (ignore case and surrounding whitespace), a table, a nonempty where object and a
  nonempty expect object. Allowed tables: {tables}.
- Use where to select the right records by exact field values. Use key for issues.tickets
  and ticket_key for issues.comments. All expectations in one criterion must match the SAME row.
- Use exactly one operator per expect field: {operators}. Text containment ignores case
  and collapses whitespace. Never require equality on an entire prose body.

CHOOSE CHECKS BY OUTCOME
Combine checks for the same record. Keep related facts in one body rule so two different
messages cannot jointly satisfy it. Include role words only when required. A list of
role words and values still accepts swapped values. Substrings can match negated words.
1. Verify the decision through structured fields when available. Use eq for an exact
   status and list_contains for one required label. Check both on the same ticket.
2. Use list_contains_all for multiple required labels. Every listed label must be present.
   Neither list operator accepts alternative spellings in a text field.
3. Use contains for one required text fragment, such as a reference code. It matches
   anywhere, so it cannot prove a required prefix appears first.
4. Use contains_all for several facts in the same record. For a release alert, check
   the prescribed marker and release identifier together. The marker alone could match
   a different release. Avoid incidental phrases from the witness.
- For example, if a handoff needs one owner and one deadline, "Sam Lee will follow up by
  09:45" and "Deadline: 09:45. Owner: Sam Lee" should both pass. Check ["Sam Lee", "09:45"],
  not ["owner", "deadline", ":45"]. Require fixed wording only where the source requires it.
- Preserve complete values, units and decisions. A topic word alone cannot establish
  a decision. For example, a job ID cannot tell us whether to pause or resume the job.
  Use an existing structured outcome to distinguish decisions whenever possible.
- Example criterion: {{"name": "Ticket routed for review", "table": "issues.tickets", \
"where": {{"key": "ABC-1"}}, "expect": {{"labels": {{"list_contains": "needs-review"}}, \
"status": {{"eq": "Investigating"}}}}}}

TEST EACH DESTINATION
- Imagine two correct answers in different words and one nearly correct answer with
  a single required fact changed. Include the original witness if it is correct.
  Apply your actual operators to all three. Retest both the old and new wording.
- In the handoff above, both correct answers should pass. "Sam Lee will follow up by
  10:45" must fail. Checking ":45" would accept the wrong hour.
- Try swapped values, reversed decisions and larger numbers. A substring check for
  "42%" also accepts "142%". Requiring "by 42%" rejects the valid answer "rose 42%".
  Likewise, "peak: 8.4%" rejects "peak error rate was 8.4%".
- Try an equivalent synonym unless the source mandates a term. Negate the decision,
  replace it with its opposite, or swap who approved what while keeping both names.
  Check for extra scope, missing units, and a planned action described as completed.
  A word fragment can match its opposite: "approved" also occurs in "disapproved".
- For equivalent wording, look for an invariant. "Sam owns the follow-up" and
  "Assigned to Sam" both name Sam. Check the assignee field if available, or the
  name when one owner is unambiguous. Preserve the decision when it too is required.
  Never put synonyms together in contains_all or list_contains_all to mean OR.
  An existing policy label can prove a decision on the issue, but cannot prove
  that a separate message communicated it.
- Strengthen a check only if it rejects a wrong answer while preserving valid alternatives.
  Never rewrite a correct witness or add formatting to the instruction to fit a grader.
  If the operators cannot distinguish the answers, keep the required facts, preserve
  existing safeguards and acknowledge the limitation. Never drop a required outcome.""".format(
    tables=", ".join(sorted(ALLOWED_TABLES)),
    operators=", ".join(sorted(ALLOWED_OPERATORS)),
)
