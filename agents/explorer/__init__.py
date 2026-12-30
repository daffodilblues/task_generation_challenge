"""One explorer discovers evidence and chooses issues in the same conversation.

explorer.py -> prompt.py + tools.py -> inspect the graph or read the workspace
    ^                     |        page_issue_finder.py follows page references
    |                     v
    +--- progress.py summarizes gaps and recent searches for the next turn

After the last turn, explorer.py assembles the chosen issues for the writing team.
"""
