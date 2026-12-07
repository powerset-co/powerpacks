# Search documentation

## Start here

| Need | Document |
| --- | --- |
| Binding search & entity invariants | [Search & Entity Product Spec](search-spec.md) |
| Product and system walkthrough | [`$search` architecture](search-architecture.md) |
| Standard-search (`depth: fast`) execution contract | [`$search` skill](../skills/search/SKILL.md) |
| Deep-search operator runbook | [Deep-mode runbook](../skills/search/deep-mode.md) |
| Deep-search engine, per stage and per file | [`primitives/deep_search/README.md`](../primitives/deep_search/README.md) |
| Re-layering plan: ponds vs. traits (2026-09-02) | [Ponds and traits](pond-trait-layering.md) |
| JD → person-traits extraction redesign (2026-09-02) | [Trait extraction redesign](trait-extraction-redesign.md) |
| How the local DuckDB is built | [LinkedIn and Modal indexing](../../indexing/docs/linkedin-modal-pipeline.md) |

The architecture page is the canonical prose description. `SKILL.md` files and
primitive CLIs are the executable contracts when implementation details matter.

## Data contracts

- [TurboPuffer query contract](turbopuffer-contract.md)
- [TurboPuffer physical schema](turbopuffer-schema.md)
- [Semantic query examples](semantic-query-examples.md)
- [Checked-in backend contracts](../contracts/README.md)
- [JSON schemas](../schemas/)

The TurboPuffer query contract explains allowed public filters and operators;
the physical-schema page names the indexed namespaces and attributes. They are
separate because a stored attribute is not automatically a supported public
filter.

## Method and evidence

- [Agentic search method](agentic-search.md) explains the recall-first sourcing
  and evidence-first judging model in implementation-neutral terms.
- [Deep-search benchmark findings](deep-search-ground-truth-status.md) preserves
  the dated measurements that motivated the method, with explicit limitations.

## Removed legacy material

Retired plans, pre-implementation proposals, compatibility redirects (`task-flow.md`,
`task-harness.md`, `search-surface.md`), and historical harness notes were removed.
Git history remains the archive for retired designs.
