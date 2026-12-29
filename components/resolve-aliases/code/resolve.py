"""Cleanup host component: re-emit the rows it reads, alias-resolved.

Fills ``subject_resolved``/``object_resolved`` with the alias table's
canonical spelling for the mention — ``""`` when the mention is unlisted.
Surfaces are untouched, so the contract's substring rule keeps holding, and
identity stays ``normalize(graph_subject(row))`` downstream (ADR-0005). The
stage re-emits every row of the stages it reads — coref links included —
so a ``replaces:`` stage can supersede them all without losing a record
type.
"""

import forge_contract as kc

parser = kc.job_parser("resolve-aliases")
parser.add_argument("--aliases", default="", help="the alias CSV; empty means no aliases")
args = parser.parse_args()
doc, schema, upstream = kc.load_job_inputs(args)
table = kc.AliasTable.from_csv(args.aliases) if args.aliases else kc.AliasTable()


def resolved(mention: str) -> str:
    """The table's canonical spelling of a mention, or ``""`` when unlisted."""
    if not mention:
        return ""
    return table.display(table.key(mention)) or ""


rows = []
for record_type in ("coref", "entity", "relation"):
    for row in upstream.get(record_type, []):
        row = dict(row)
        row["subject_resolved"] = resolved(row["subject"])
        row["object_resolved"] = resolved(row["object"])
        rows.append(row)
kc.finish(rows, args)
