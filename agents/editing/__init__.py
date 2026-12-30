"""Read the editing stage in this order.

editor.py       Assign validated tasks to parallel editors and save the final suite.
evidence.py     Collect the records and potential grading mistakes each editor sees.
prompt.py       Tell the model how to judge the instruction, grader and witness.
tools.py        Handle accept_task and revise_task.

Follow a revision through the checks:
    numeric_edits.py -> generate alternative times and percentages
    semantic_probes.py -> try word changes, opposite decisions, role swaps and units
    grader_checks.py -> try one alternative against a grader's text rules
    regressions.py   -> compare old and new results, then check the editor's examples

TaskSuite in writing/task_suite.py runs the supplied validator and original witness replay.
"""
