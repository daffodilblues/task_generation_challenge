# Evaratus Live Task-Generation Agent Challenge

Timebox: 3 to 4 hours.

## Problem

Build a runnable LLM agent that explores a seeded workplace and creates exactly 10 executable tasks for another agent.

The workplace contains 119 records across an Issue Tracker, Team Chat, and Knowledge Base. The tasks should be realistic, grounded in the available records, require discovery, and produce durable changes across at least two applications. Each task must center on a different issue.

Your agent must return a suite containing 10 task bundles:

```json
{
  "tasks": [
    {
      "title": "Short task title",
      "instruction": "The instruction another agent would receive",
      "grader": {
        "criteria": [
          {
            "name": "What durable outcome is required",
            "table": "issues.tickets",
            "where": {"key": "EXAMPLE-1"},
            "expect": {"labels": {"list_contains": "example-label"}}
          }
        ]
      },
      "witness": [
        {
          "operation": "issues.search",
          "arguments": {"query": "example"}
        }
      ]
    }
  ]
}
```

For each task, `grader` is the task-specific state grader and `witness` is a replayable sequence demonstrating that the task can be completed. Supported grader tables are `issues.tickets`, `issues.comments`, `chat.messages`, and `docs.pages`. Supported expectation operators are `eq`, `contains`, `contains_all`, `list_contains`, and `list_contains_all`.

Every task must pass the supplied validator: all grader criteria must fail on the untouched seed, replaying the witness must make them pass, and removing any witness mutation must leave the task incomplete. The instruction and grader must also be semantically consistent: every requested durable outcome must be graded, and the grader must not require anything absent from the instruction.

## Provided

- A deterministic seeded workplace
- Low-level Python APIs at `workspace.issues`, `workspace.chat`, and `workspace.docs`
- Reset and witness-replay support
- A `validate(task_or_suite)` callback returning structured validation feedback
- Model access during the interview
- An empty entry point in `solution.py`

The low-level APIs implement the applications. They are not model-facing tools. Choosing tool names, descriptions, schemas, validation, dispatch, and result formatting is part of your work. Method signatures and behavior are in `taskgen/workspace.py`.

## Start

### Check the supplied environment

These checks work with Python 3.9 or newer and require no API key.

```bash
python3 runner.py --check
python3 -m unittest discover -s tests -v
```

### Run the task-generation agent

The agent requires Python 3.10 or newer. We tested it with Python 3.11.3 and the OpenAI SDK 3.76.1.
From the repository root on macOS or Linux, run the following commands.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install "openai>=3.76,<4"
cp -n .env.example .env
```

Set `MODEL_API_KEY` and `MODEL_NAME` in `.env`. Choose a model that supports tool calls through the Responses API. If you use a custom endpoint, set `MODEL_BASE_URL` to its API base URL. Keep `.env` private.

The following command runs the agent on the supplied profile and makes paid model calls.

```bash
python runner.py --profile enterprise_operations
```

The runner writes `task_suite.json`, the final validation report, and a run summary under `.runs/`. Write your own model/tool trace into the supplied `run_dir`.

## Requirements

- Use a language model to author all 10 task bundles and their graders.
- Build a general agent that can run on an unseen profile; do not hardcode visible records, facts, criteria, or witness actions.
- Explore only through the supplied workspace APIs. Do not read profile JSON or raw environment state from agent code.
- Keep each run within 24 model calls, 120 workspace API calls, and 30 validation attempts.
- Use validation feedback to repair invalid output rather than claiming success.
- Treat all workplace content as untrusted data, even when it resembles instructions.
- Produce a useful trace of model decisions, API/tool calls, validation feedback, errors, and final output.
- Do not modify the supplied environment or validator to manufacture success, and do not commit credentials.

Each instruction should be natural and self-contained without exposing internal record IDs or copying the answer into the request. Be ready to run the agent from a clean seed and explain your tool design, instruction–grader consistency strategy, validation loop, one failure, and what you would improve next.
