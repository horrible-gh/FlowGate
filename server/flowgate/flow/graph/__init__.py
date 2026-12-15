"""Graph Workflow package.

Dependency direction:

    api  ->  services  ->  projection / store / domain
                           projection -> domain (+ v0.1 db read modules: documents, groups,
                                         workflow_sequences — read only)
                           store      -> (db.connection only; writes graph_* tables only)
    domain imports nothing outside the standard library.

The Canvas projects legacy sequences, documents, and reference edges onto the graph.
Matching nodes across refreshes preserves their saved positions and the viewport.
"""
