# Task generation solution

Start with [solution.py](solution.py). The runner calls `generate_tasks()` to build a graph of the records the agent discovers, select issues, and produce ten validated tasks.

[Open the full architecture diagram (SVG)](diagrams/architecture.svg) to follow discovery, writing, validation, retries and editing.

## Code walkthrough

| Folder | What happens here |
| --- | --- |
| [graph/](graph/) | Reads workspace records, caches results and stores a partial graph in SQLite. Includes the graph replay viewer. |
| [agents/explorer/](agents/explorer/) | Searches the workspace, follows links and selects issues with supporting evidence. Keeps spare candidates when available. |
| [agents/writing/](agents/writing/) | Writers draft instructions, graders and witnesses in parallel. They use validation feedback to repair rejected drafts. |
| [agents/editing/](agents/editing/) | Editors check each task against its evidence and test whether the grader accepts alternative answers. Revisions must pass validation. |
| [agents/](agents/) | [team.py](agents/team.py) coordinates writers and editors and keeps the last suite that passed validation. [limits.py](agents/limits.py) defines budgets and batch sizes. |
| [agents/models/](agents/models/) | Calls the model and tracks the request budget shared across all stages. |
| [tracing/](tracing/) | Records model calls, tool results and validation feedback for the live viewer. |

## Tests and profiles

- [agent_tests/](agent_tests/) contains tests and experiments for the solution.
- [adversarial_profiles/](adversarial_profiles/) contains additional test workspaces and scoring scripts.
- [taskgen/](taskgen/), [profiles/](profiles/) and [tests/](tests/) contain the supplied workspace and validators, original profile and framework tests.

The [assignment README](README.md) describes the challenge. The solution requires Python 3.10+ and the OpenAI SDK listed in [pyproject.toml](pyproject.toml). See [.env.example](.env.example) for model settings.
