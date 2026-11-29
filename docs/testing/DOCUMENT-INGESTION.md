# Document ingestion

No ingestion code changed in this pass. Document 77 was not reprocessed by the two restarts (status stayed `ready`, 613 pages, 6,065 chunks).

Existing extraction tests passed in the full suite. The 25 skips include extraction cases whose fixture files are not in the repository (`data/` is gitignored). Those skips are not evidence that extraction succeeded on those files.

Chunk boundaries for code, tables, and figures were not re-audited against the uploaded book. Do not copy book pages into fixtures.
