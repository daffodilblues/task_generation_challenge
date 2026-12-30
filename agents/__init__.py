"""Follow a task from the first search to the final suite.

solution.py -> explorer/explorer.py <-> graph/
                      |
                 chosen issues
                      v
                   team.py -> writing/ -> editing/ -> validated suite
                                 ^    |
                                 +----+ validator feedback

Each role keeps its prompt and tools beside its implementation.
"""
