// The server's own Canvas answers (with and without collapse=conversation) and document reads of six Flows, and the routes that serve them.
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { notFound, serverError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'

export interface ServerFlow {
  collapsed: Record<string, any>
  whole: Record<string, any>
  documents: Array<Record<string, unknown>>
}

// Server output (its legacy projector and canvas placement run unchanged, no saved layout): p.ui.0011 a v0.1 root with no slot yet, a conversation between its
// documents; p.ui.0012 a v0.1 Flow whose root was cancelled, one slot left; p.ui.0013 an unassigned Flow with
// documents R, CH, D; p.ui.0014 a v0.1 Flow with no slot whose root was replaced twice (0001-R -> 0002-R ->
// 0005-R); p.ui.0015 a v0.1 Flow with no slot whose root was cancelled and whose first document replaced an
// older one; p.ui.0016 a v0.1 root with two slots and conversations between the documents.
export const SERVER_CANVAS: Record<string, ServerFlow> = {
  "p.ui.0011": {
    "collapsed": {
      "ok": true,
      "flow_id": "p.ui.0011",
      "project_id": "p",
      "ownership": {"state": "v01", "sequence_root_doc_id": "p.ui.0011.0001-R", "graph_revision_no": null, "assigned_at": null},
      "projection": "sequence",
      "view": null,
      "graph": {"draft": null, "latest_revision_no": null, "root_binding": null},
      "nodes": [
        {"node_key": "doc:p.ui.0011.0001-R", "identity_source": "document", "origin": "document", "kind": "requirement", "doc_type": "R", "title": "R 1", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0011.0001-R", "type_code": "R", "seq": 1, "title": "R 1", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 0, "y": 0, "source": "auto"}},
        {"node_key": "doc:p.ui.0011.0002-NR", "identity_source": "document", "origin": "document", "kind": "research", "doc_type": "NR", "title": "NR 2", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0011.0002-NR", "type_code": "NR", "seq": 2, "title": "NR 2", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 260, "y": 180, "source": "auto"}},
        {"node_key": "doc:p.ui.0011.0004-D", "identity_source": "document", "origin": "document", "kind": "design", "doc_type": "D", "title": "D 4", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0011.0004-D", "type_code": "D", "seq": 4, "title": "D 4", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 780, "y": 180, "source": "auto"}},
      ],
      "edges": [],
      "external_relations": [],
      "viewport": null,
      "run": null,
      "identity": {"sequence_tag": null, "rematched": false, "retired_node_keys": []},
      "collapsed": {
        "applied": ["conversation"],
        "ignored_keys": [],
        "hidden_counts": {"conversation": 1},
      },
    },
    "whole": {
      "ok": true,
      "flow_id": "p.ui.0011",
      "project_id": "p",
      "ownership": {"state": "v01", "sequence_root_doc_id": "p.ui.0011.0001-R", "graph_revision_no": null, "assigned_at": null},
      "projection": "sequence",
      "view": null,
      "graph": {"draft": null, "latest_revision_no": null, "root_binding": null},
      "nodes": [
        {"node_key": "doc:p.ui.0011.0001-R", "identity_source": "document", "origin": "document", "kind": "requirement", "doc_type": "R", "title": "R 1", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0011.0001-R", "type_code": "R", "seq": 1, "title": "R 1", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 0, "y": 0, "source": "auto"}},
        {"node_key": "doc:p.ui.0011.0002-NR", "identity_source": "document", "origin": "document", "kind": "research", "doc_type": "NR", "title": "NR 2", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0011.0002-NR", "type_code": "NR", "seq": 2, "title": "NR 2", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 260, "y": 180, "source": "auto"}},
        {"node_key": "doc:p.ui.0011.0003-CH", "identity_source": "document", "origin": "document", "kind": "memo", "doc_type": "CH", "title": "CH 3", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0011.0003-CH", "type_code": "CH", "seq": 3, "title": "CH 3", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 520, "y": 180, "source": "auto"}},
        {"node_key": "doc:p.ui.0011.0004-D", "identity_source": "document", "origin": "document", "kind": "design", "doc_type": "D", "title": "D 4", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0011.0004-D", "type_code": "D", "seq": 4, "title": "D 4", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 780, "y": 180, "source": "auto"}},
      ],
      "edges": [],
      "external_relations": [],
      "viewport": null,
      "run": null,
      "identity": {"sequence_tag": null, "rematched": false, "retired_node_keys": []},
      "collapsed": {
        "applied": [],
        "ignored_keys": [],
        "hidden_counts": {},
      },
    },
    "documents": [
      {"doc_id": "p.ui.0011.0001-R", "group_id": "p.ui.0011", "status": "open", "superseded_by": null, "type_code": "R", "seq": 1, "title": "R 1"},
      {"doc_id": "p.ui.0011.0002-NR", "group_id": "p.ui.0011", "status": "open", "superseded_by": null, "type_code": "NR", "seq": 2, "title": "NR 2"},
      {"doc_id": "p.ui.0011.0003-CH", "group_id": "p.ui.0011", "status": "open", "superseded_by": null, "type_code": "CH", "seq": 3, "title": "CH 3"},
      {"doc_id": "p.ui.0011.0004-D", "group_id": "p.ui.0011", "status": "open", "superseded_by": null, "type_code": "D", "seq": 4, "title": "D 4"},
    ],
  },
  "p.ui.0012": {
    "collapsed": {
      "ok": true,
      "flow_id": "p.ui.0012",
      "project_id": "p",
      "ownership": {"state": "v01", "sequence_root_doc_id": "p.ui.0012.0001-R", "graph_revision_no": null, "assigned_at": null},
      "projection": "sequence",
      "view": null,
      "graph": {"draft": null, "latest_revision_no": null, "root_binding": null},
      "nodes": [
        {"node_key": "slot_21", "identity_source": "sequence_item", "origin": "sequence_slot", "kind": "task", "doc_type": "T", "title": "T#1", "state": "draft", "editable": {"move": true, "structure": false}, "document": null, "slot": {"item_id": 21, "item_seq": 1, "order": 1, "type": "T", "label": "T#1", "derived_status": "pending", "protected": false, "source_wp_card_id": null}, "graph_node": null, "node_run": null, "position": {"x": 0, "y": 0, "source": "auto"}},
        {"node_key": "doc:p.ui.0012.0002-D", "identity_source": "document", "origin": "document", "kind": "design", "doc_type": "D", "title": "D 2", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0012.0002-D", "type_code": "D", "seq": 2, "title": "D 2", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 260, "y": 180, "source": "auto"}},
      ],
      "edges": [],
      "external_relations": [],
      "viewport": null,
      "run": null,
      "identity": {"sequence_tag": null, "rematched": false, "retired_node_keys": []},
      "collapsed": {
        "applied": ["conversation"],
        "ignored_keys": [],
        "hidden_counts": {},
      },
    },
    "whole": {
      "ok": true,
      "flow_id": "p.ui.0012",
      "project_id": "p",
      "ownership": {"state": "v01", "sequence_root_doc_id": "p.ui.0012.0001-R", "graph_revision_no": null, "assigned_at": null},
      "projection": "sequence",
      "view": null,
      "graph": {"draft": null, "latest_revision_no": null, "root_binding": null},
      "nodes": [
        {"node_key": "slot_21", "identity_source": "sequence_item", "origin": "sequence_slot", "kind": "task", "doc_type": "T", "title": "T#1", "state": "draft", "editable": {"move": true, "structure": false}, "document": null, "slot": {"item_id": 21, "item_seq": 1, "order": 1, "type": "T", "label": "T#1", "derived_status": "pending", "protected": false, "source_wp_card_id": null}, "graph_node": null, "node_run": null, "position": {"x": 0, "y": 0, "source": "auto"}},
        {"node_key": "doc:p.ui.0012.0002-D", "identity_source": "document", "origin": "document", "kind": "design", "doc_type": "D", "title": "D 2", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0012.0002-D", "type_code": "D", "seq": 2, "title": "D 2", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 260, "y": 180, "source": "auto"}},
      ],
      "edges": [],
      "external_relations": [],
      "viewport": null,
      "run": null,
      "identity": {"sequence_tag": null, "rematched": false, "retired_node_keys": []},
      "collapsed": {
        "applied": [],
        "ignored_keys": [],
        "hidden_counts": {},
      },
    },
    "documents": [
      {"doc_id": "p.ui.0012.0001-R", "group_id": "p.ui.0012", "status": "cancelled", "superseded_by": null, "type_code": "R", "seq": 1, "title": "R 1"},
      {"doc_id": "p.ui.0012.0002-D", "group_id": "p.ui.0012", "status": "open", "superseded_by": null, "type_code": "D", "seq": 2, "title": "D 2"},
    ],
  },
  "p.ui.0013": {
    "collapsed": {
      "ok": true,
      "flow_id": "p.ui.0013",
      "project_id": "p",
      "ownership": {"state": "unassigned", "sequence_root_doc_id": null, "graph_revision_no": null, "assigned_at": null},
      "projection": "documents",
      "view": null,
      "graph": {"draft": null, "latest_revision_no": null, "root_binding": null},
      "nodes": [
        {"node_key": "doc:p.ui.0013.0001-R", "identity_source": "document", "origin": "document", "kind": "requirement", "doc_type": "R", "title": "R 1", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0013.0001-R", "type_code": "R", "seq": 1, "title": "R 1", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 0, "y": 0, "source": "auto"}},
        {"node_key": "doc:p.ui.0013.0003-D", "identity_source": "document", "origin": "document", "kind": "design", "doc_type": "D", "title": "D 3", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0013.0003-D", "type_code": "D", "seq": 3, "title": "D 3", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 520, "y": 0, "source": "auto"}},
      ],
      "edges": [],
      "external_relations": [],
      "viewport": null,
      "run": null,
      "identity": {"sequence_tag": null, "rematched": false, "retired_node_keys": []},
      "collapsed": {
        "applied": ["conversation"],
        "ignored_keys": [],
        "hidden_counts": {"conversation": 1},
      },
    },
    "whole": {
      "ok": true,
      "flow_id": "p.ui.0013",
      "project_id": "p",
      "ownership": {"state": "unassigned", "sequence_root_doc_id": null, "graph_revision_no": null, "assigned_at": null},
      "projection": "documents",
      "view": null,
      "graph": {"draft": null, "latest_revision_no": null, "root_binding": null},
      "nodes": [
        {"node_key": "doc:p.ui.0013.0001-R", "identity_source": "document", "origin": "document", "kind": "requirement", "doc_type": "R", "title": "R 1", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0013.0001-R", "type_code": "R", "seq": 1, "title": "R 1", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 0, "y": 0, "source": "auto"}},
        {"node_key": "doc:p.ui.0013.0002-CH", "identity_source": "document", "origin": "document", "kind": "memo", "doc_type": "CH", "title": "CH 2", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0013.0002-CH", "type_code": "CH", "seq": 2, "title": "CH 2", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 260, "y": 0, "source": "auto"}},
        {"node_key": "doc:p.ui.0013.0003-D", "identity_source": "document", "origin": "document", "kind": "design", "doc_type": "D", "title": "D 3", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0013.0003-D", "type_code": "D", "seq": 3, "title": "D 3", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 520, "y": 0, "source": "auto"}},
      ],
      "edges": [],
      "external_relations": [],
      "viewport": null,
      "run": null,
      "identity": {"sequence_tag": null, "rematched": false, "retired_node_keys": []},
      "collapsed": {
        "applied": [],
        "ignored_keys": [],
        "hidden_counts": {},
      },
    },
    "documents": [
      {"doc_id": "p.ui.0013.0001-R", "group_id": "p.ui.0013", "status": "open", "superseded_by": null, "type_code": "R", "seq": 1, "title": "R 1"},
      {"doc_id": "p.ui.0013.0002-CH", "group_id": "p.ui.0013", "status": "open", "superseded_by": null, "type_code": "CH", "seq": 2, "title": "CH 2"},
      {"doc_id": "p.ui.0013.0003-D", "group_id": "p.ui.0013", "status": "open", "superseded_by": null, "type_code": "D", "seq": 3, "title": "D 3"},
    ],
  },
  "p.ui.0014": {
    "collapsed": {
      "ok": true,
      "flow_id": "p.ui.0014",
      "project_id": "p",
      "ownership": {"state": "v01", "sequence_root_doc_id": "p.ui.0014.0001-R", "graph_revision_no": null, "assigned_at": null},
      "projection": "sequence",
      "view": null,
      "graph": {"draft": null, "latest_revision_no": null, "root_binding": null},
      "nodes": [
        {"node_key": "doc:p.ui.0014.0005-R", "identity_source": "document", "origin": "document", "kind": "requirement", "doc_type": "R", "title": "R 5", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0014.0005-R", "type_code": "R", "seq": 5, "title": "R 5", "doc_review_status": "approved", "status": "open", "supersedes": ["p.ui.0014.0002-R"]}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 0, "y": 0, "source": "auto"}},
        {"node_key": "doc:p.ui.0014.0003-D", "identity_source": "document", "origin": "document", "kind": "design", "doc_type": "D", "title": "D 3", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0014.0003-D", "type_code": "D", "seq": 3, "title": "D 3", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 260, "y": 180, "source": "auto"}},
        {"node_key": "doc:p.ui.0014.0004-D", "identity_source": "document", "origin": "document", "kind": "design", "doc_type": "D", "title": "D 4", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0014.0004-D", "type_code": "D", "seq": 4, "title": "D 4", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 520, "y": 180, "source": "auto"}},
      ],
      "edges": [],
      "external_relations": [],
      "viewport": null,
      "run": null,
      "identity": {"sequence_tag": null, "rematched": false, "retired_node_keys": []},
      "collapsed": {
        "applied": ["conversation"],
        "ignored_keys": [],
        "hidden_counts": {},
      },
    },
    "whole": {
      "ok": true,
      "flow_id": "p.ui.0014",
      "project_id": "p",
      "ownership": {"state": "v01", "sequence_root_doc_id": "p.ui.0014.0001-R", "graph_revision_no": null, "assigned_at": null},
      "projection": "sequence",
      "view": null,
      "graph": {"draft": null, "latest_revision_no": null, "root_binding": null},
      "nodes": [
        {"node_key": "doc:p.ui.0014.0005-R", "identity_source": "document", "origin": "document", "kind": "requirement", "doc_type": "R", "title": "R 5", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0014.0005-R", "type_code": "R", "seq": 5, "title": "R 5", "doc_review_status": "approved", "status": "open", "supersedes": ["p.ui.0014.0002-R"]}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 0, "y": 0, "source": "auto"}},
        {"node_key": "doc:p.ui.0014.0003-D", "identity_source": "document", "origin": "document", "kind": "design", "doc_type": "D", "title": "D 3", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0014.0003-D", "type_code": "D", "seq": 3, "title": "D 3", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 260, "y": 180, "source": "auto"}},
        {"node_key": "doc:p.ui.0014.0004-D", "identity_source": "document", "origin": "document", "kind": "design", "doc_type": "D", "title": "D 4", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0014.0004-D", "type_code": "D", "seq": 4, "title": "D 4", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 520, "y": 180, "source": "auto"}},
      ],
      "edges": [],
      "external_relations": [],
      "viewport": null,
      "run": null,
      "identity": {"sequence_tag": null, "rematched": false, "retired_node_keys": []},
      "collapsed": {
        "applied": [],
        "ignored_keys": [],
        "hidden_counts": {},
      },
    },
    "documents": [
      {"doc_id": "p.ui.0014.0001-R", "group_id": "p.ui.0014", "status": "open", "superseded_by": "p.ui.0014.0002-R", "type_code": "R", "seq": 1, "title": "R 1"},
      {"doc_id": "p.ui.0014.0002-R", "group_id": "p.ui.0014", "status": "open", "superseded_by": "p.ui.0014.0005-R", "type_code": "R", "seq": 2, "title": "R 2"},
      {"doc_id": "p.ui.0014.0003-D", "group_id": "p.ui.0014", "status": "open", "superseded_by": null, "type_code": "D", "seq": 3, "title": "D 3"},
      {"doc_id": "p.ui.0014.0004-D", "group_id": "p.ui.0014", "status": "open", "superseded_by": null, "type_code": "D", "seq": 4, "title": "D 4"},
      {"doc_id": "p.ui.0014.0005-R", "group_id": "p.ui.0014", "status": "open", "superseded_by": null, "type_code": "R", "seq": 5, "title": "R 5"},
    ],
  },
  "p.ui.0015": {
    "collapsed": {
      "ok": true,
      "flow_id": "p.ui.0015",
      "project_id": "p",
      "ownership": {"state": "v01", "sequence_root_doc_id": "p.ui.0015.0001-R", "graph_revision_no": null, "assigned_at": null},
      "projection": "sequence",
      "view": null,
      "graph": {"draft": null, "latest_revision_no": null, "root_binding": null},
      "nodes": [
        {"node_key": "doc:p.ui.0015.0003-D", "identity_source": "document", "origin": "document", "kind": "design", "doc_type": "D", "title": "D 3", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0015.0003-D", "type_code": "D", "seq": 3, "title": "D 3", "doc_review_status": "approved", "status": "open", "supersedes": ["p.ui.0015.0002-D"]}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 260, "y": 180, "source": "auto"}},
        {"node_key": "doc:p.ui.0015.0004-NR", "identity_source": "document", "origin": "document", "kind": "research", "doc_type": "NR", "title": "NR 4", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0015.0004-NR", "type_code": "NR", "seq": 4, "title": "NR 4", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 520, "y": 180, "source": "auto"}},
      ],
      "edges": [],
      "external_relations": [],
      "viewport": null,
      "run": null,
      "identity": {"sequence_tag": null, "rematched": false, "retired_node_keys": []},
      "collapsed": {
        "applied": ["conversation"],
        "ignored_keys": [],
        "hidden_counts": {},
      },
    },
    "whole": {
      "ok": true,
      "flow_id": "p.ui.0015",
      "project_id": "p",
      "ownership": {"state": "v01", "sequence_root_doc_id": "p.ui.0015.0001-R", "graph_revision_no": null, "assigned_at": null},
      "projection": "sequence",
      "view": null,
      "graph": {"draft": null, "latest_revision_no": null, "root_binding": null},
      "nodes": [
        {"node_key": "doc:p.ui.0015.0003-D", "identity_source": "document", "origin": "document", "kind": "design", "doc_type": "D", "title": "D 3", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0015.0003-D", "type_code": "D", "seq": 3, "title": "D 3", "doc_review_status": "approved", "status": "open", "supersedes": ["p.ui.0015.0002-D"]}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 260, "y": 180, "source": "auto"}},
        {"node_key": "doc:p.ui.0015.0004-NR", "identity_source": "document", "origin": "document", "kind": "research", "doc_type": "NR", "title": "NR 4", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0015.0004-NR", "type_code": "NR", "seq": 4, "title": "NR 4", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 520, "y": 180, "source": "auto"}},
      ],
      "edges": [],
      "external_relations": [],
      "viewport": null,
      "run": null,
      "identity": {"sequence_tag": null, "rematched": false, "retired_node_keys": []},
      "collapsed": {
        "applied": [],
        "ignored_keys": [],
        "hidden_counts": {},
      },
    },
    "documents": [
      {"doc_id": "p.ui.0015.0001-R", "group_id": "p.ui.0015", "status": "cancelled", "superseded_by": null, "type_code": "R", "seq": 1, "title": "R 1"},
      {"doc_id": "p.ui.0015.0002-D", "group_id": "p.ui.0015", "status": "open", "superseded_by": "p.ui.0015.0003-D", "type_code": "D", "seq": 2, "title": "D 2"},
      {"doc_id": "p.ui.0015.0003-D", "group_id": "p.ui.0015", "status": "open", "superseded_by": null, "type_code": "D", "seq": 3, "title": "D 3"},
      {"doc_id": "p.ui.0015.0004-NR", "group_id": "p.ui.0015", "status": "open", "superseded_by": null, "type_code": "NR", "seq": 4, "title": "NR 4"},
    ],
  },
  "p.ui.0016": {
    "collapsed": {
      "ok": true,
      "flow_id": "p.ui.0016",
      "project_id": "p",
      "ownership": {"state": "v01", "sequence_root_doc_id": "p.ui.0016.0001-R", "graph_revision_no": null, "assigned_at": null},
      "projection": "sequence",
      "view": null,
      "graph": {"draft": null, "latest_revision_no": null, "root_binding": null},
      "nodes": [
        {"node_key": "doc:p.ui.0016.0001-R", "identity_source": "document", "origin": "document", "kind": "requirement", "doc_type": "R", "title": "R 1", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0016.0001-R", "type_code": "R", "seq": 1, "title": "R 1", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 0, "y": 0, "source": "auto"}},
        {"node_key": "slot_61", "identity_source": "sequence_item", "origin": "sequence_slot", "kind": "design", "doc_type": "D", "title": "D 3", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0016.0003-D", "type_code": "D", "seq": 3, "title": "D 3", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": {"item_id": 61, "item_seq": 1, "order": 1, "type": "D", "label": "D#1", "derived_status": "in_progress", "protected": false, "source_wp_card_id": null}, "graph_node": null, "node_run": null, "position": {"x": 260, "y": 0, "source": "auto"}},
        {"node_key": "slot_62", "identity_source": "sequence_item", "origin": "sequence_slot", "kind": "task", "doc_type": "T", "title": "T#2", "state": "draft", "editable": {"move": true, "structure": false}, "document": null, "slot": {"item_id": 62, "item_seq": 2, "order": 2, "type": "T", "label": "T#2", "derived_status": "pending", "protected": false, "source_wp_card_id": null}, "graph_node": null, "node_run": null, "position": {"x": 520, "y": 0, "source": "auto"}},
        {"node_key": "doc:p.ui.0016.0005-TR", "identity_source": "document", "origin": "document", "kind": "task", "doc_type": "TR", "title": "TR 5", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0016.0005-TR", "type_code": "TR", "seq": 5, "title": "TR 5", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 780, "y": 180, "source": "auto"}},
        {"node_key": "doc:p.ui.0016.0006-NR", "identity_source": "document", "origin": "document", "kind": "research", "doc_type": "NR", "title": "NR 6", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0016.0006-NR", "type_code": "NR", "seq": 6, "title": "NR 6", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 1040, "y": 180, "source": "auto"}},
      ],
      "edges": [
        {"edge_id": "seq:doc:p.ui.0016.0001-R>slot_61", "edge_class": "execution", "origin": "sequence", "source": "doc:p.ui.0016.0001-R", "target": "slot_61", "relation": null, "condition": null, "editable": false},
        {"edge_id": "seq:slot_61>slot_62", "edge_class": "execution", "origin": "sequence", "source": "slot_61", "target": "slot_62", "relation": null, "condition": null, "editable": false},
      ],
      "external_relations": [],
      "viewport": null,
      "run": null,
      "identity": {"sequence_tag": null, "rematched": false, "retired_node_keys": []},
      "collapsed": {
        "applied": ["conversation"],
        "ignored_keys": [],
        "hidden_counts": {"conversation": 2},
      },
    },
    "whole": {
      "ok": true,
      "flow_id": "p.ui.0016",
      "project_id": "p",
      "ownership": {"state": "v01", "sequence_root_doc_id": "p.ui.0016.0001-R", "graph_revision_no": null, "assigned_at": null},
      "projection": "sequence",
      "view": null,
      "graph": {"draft": null, "latest_revision_no": null, "root_binding": null},
      "nodes": [
        {"node_key": "doc:p.ui.0016.0001-R", "identity_source": "document", "origin": "document", "kind": "requirement", "doc_type": "R", "title": "R 1", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0016.0001-R", "type_code": "R", "seq": 1, "title": "R 1", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 0, "y": 0, "source": "auto"}},
        {"node_key": "slot_61", "identity_source": "sequence_item", "origin": "sequence_slot", "kind": "design", "doc_type": "D", "title": "D 3", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0016.0003-D", "type_code": "D", "seq": 3, "title": "D 3", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": {"item_id": 61, "item_seq": 1, "order": 1, "type": "D", "label": "D#1", "derived_status": "in_progress", "protected": false, "source_wp_card_id": null}, "graph_node": null, "node_run": null, "position": {"x": 260, "y": 0, "source": "auto"}},
        {"node_key": "slot_62", "identity_source": "sequence_item", "origin": "sequence_slot", "kind": "task", "doc_type": "T", "title": "T#2", "state": "draft", "editable": {"move": true, "structure": false}, "document": null, "slot": {"item_id": 62, "item_seq": 2, "order": 2, "type": "T", "label": "T#2", "derived_status": "pending", "protected": false, "source_wp_card_id": null}, "graph_node": null, "node_run": null, "position": {"x": 520, "y": 0, "source": "auto"}},
        {"node_key": "doc:p.ui.0016.0002-Q", "identity_source": "document", "origin": "document", "kind": "memo", "doc_type": "Q", "title": "Q 2", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0016.0002-Q", "type_code": "Q", "seq": 2, "title": "Q 2", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 260, "y": 180, "source": "auto"}},
        {"node_key": "doc:p.ui.0016.0004-CH", "identity_source": "document", "origin": "document", "kind": "memo", "doc_type": "CH", "title": "CH 4", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0016.0004-CH", "type_code": "CH", "seq": 4, "title": "CH 4", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 520, "y": 180, "source": "auto"}},
        {"node_key": "doc:p.ui.0016.0005-TR", "identity_source": "document", "origin": "document", "kind": "task", "doc_type": "TR", "title": "TR 5", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0016.0005-TR", "type_code": "TR", "seq": 5, "title": "TR 5", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 780, "y": 180, "source": "auto"}},
        {"node_key": "doc:p.ui.0016.0006-NR", "identity_source": "document", "origin": "document", "kind": "research", "doc_type": "NR", "title": "NR 6", "state": "done", "editable": {"move": true, "structure": false}, "document": {"doc_id": "p.ui.0016.0006-NR", "type_code": "NR", "seq": 6, "title": "NR 6", "doc_review_status": "approved", "status": "open", "supersedes": []}, "slot": null, "graph_node": null, "node_run": null, "position": {"x": 1040, "y": 180, "source": "auto"}},
      ],
      "edges": [
        {"edge_id": "seq:doc:p.ui.0016.0001-R>slot_61", "edge_class": "execution", "origin": "sequence", "source": "doc:p.ui.0016.0001-R", "target": "slot_61", "relation": null, "condition": null, "editable": false},
        {"edge_id": "seq:slot_61>slot_62", "edge_class": "execution", "origin": "sequence", "source": "slot_61", "target": "slot_62", "relation": null, "condition": null, "editable": false},
      ],
      "external_relations": [],
      "viewport": null,
      "run": null,
      "identity": {"sequence_tag": null, "rematched": false, "retired_node_keys": []},
      "collapsed": {
        "applied": [],
        "ignored_keys": [],
        "hidden_counts": {},
      },
    },
    "documents": [
      {"doc_id": "p.ui.0016.0001-R", "group_id": "p.ui.0016", "status": "open", "superseded_by": null, "type_code": "R", "seq": 1, "title": "R 1"},
      {"doc_id": "p.ui.0016.0002-Q", "group_id": "p.ui.0016", "status": "open", "superseded_by": null, "type_code": "Q", "seq": 2, "title": "Q 2"},
      {"doc_id": "p.ui.0016.0003-D", "group_id": "p.ui.0016", "status": "open", "superseded_by": null, "type_code": "D", "seq": 3, "title": "D 3"},
      {"doc_id": "p.ui.0016.0004-CH", "group_id": "p.ui.0016", "status": "open", "superseded_by": null, "type_code": "CH", "seq": 4, "title": "CH 4"},
      {"doc_id": "p.ui.0016.0005-TR", "group_id": "p.ui.0016", "status": "open", "superseded_by": null, "type_code": "TR", "seq": 5, "title": "TR 5"},
      {"doc_id": "p.ui.0016.0006-NR", "group_id": "p.ui.0016", "status": "open", "superseded_by": null, "type_code": "NR", "seq": 6, "title": "NR 6"},
    ],
  },
}

const flowOf = (request: RecordedRequest) => decodeURIComponent(request.path.split('/')[4] ?? '')

/** Answer the Canvas reads (`fail.whole`: the read without collapse fails), the v0.1 document reads and the layout saves of these Flows. */
export function serveServerCanvas() {
  const fail = { whole: false }
  apiFake.on('* /*', notFound())
  signedIn()
  apiFake.on('GET /api/v1/flows/:flow/canvas', (request) => {
    const flow = SERVER_CANVAS[flowOf(request)]
    if (!flow) return notFound()
    if (request.query.collapse === 'conversation') return apiFake.ok(flow.collapsed)
    if (request.query.collapse === undefined && !fail.whole) return apiFake.ok(flow.whole)
    return serverError(`no canvas for collapse=${String(request.query.collapse)}`)
  })
  apiFake.on('GET /api/v1/documents/:doc', (request) => {
    const found = Object.values(SERVER_CANVAS).flatMap((flow) => flow.documents).find((doc) => doc.doc_id === flowOf(request))
    return found ? apiFake.ok(found) : notFound()
  })
  apiFake.on('PUT /api/v1/flows/:flow/canvas/layout', apiFake.ok({ ok: true, saved_positions: 1, viewport_saved: false, ignored: [] }))
  return { fail }
}

const isCanvas = (request: RecordedRequest) => request.method === 'GET' && /\/canvas$/.test(request.path)

/** The `collapse` query of every Canvas read, in order. */
export const canvasReadCollapses = () => apiFake.requests.filter(isCanvas).map((request) => request.query.collapse)
export const wholeReads = () => apiFake.requests.filter((request) => isCanvas(request) && request.query.collapse === undefined).length
export const documentReads = () => apiFake.requests
  .filter((request) => request.method === 'GET' && /\/documents\//.test(request.path))
  .map((request) => request.path.split('/').pop())
