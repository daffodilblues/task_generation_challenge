"""Discover workplace records and preserve the evidence behind each selection.

Explorer -> PageIssueFinder or direct search -> WorkplaceReader -> workspace APIs
                               |
                       normalize_records
                               v
ReferenceIndex <------> WorkplaceGraph (graph.sqlite) -> graph.jsonl -> viewer
                               |
                    candidates and evidence
                               v
                     Explorer -> chosen issues -> writers
"""
