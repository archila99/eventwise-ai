# Retrieval evaluation

The file-index scorer `eval/retrieval_eval.py` was removed. It scored a private gold file against `.cache/index`, which is not the library the app searches. Do not quote a Recall@K, MRR, or nDCG figure from this change. The festival gold file and the older hybrid comparison belong to earlier commits; they are not a score for the uploaded book.

For the ticket-counter question the live retriever, restricted to document 77, returned passages the answer then cited:

- Preventing Lost Updates, p. 266, including `SELECT ... FOR UPDATE` and the note that application logic still has to be checked.
- The Meaning of ACID, p. 248, atomic increment.
- Write Skew and Phantoms, p. 273, locking booking rows and then checking overlaps.
- The End-to-End Argument, p. 540, insert and update in one transaction.

Warm retrieval inside the ask call was 54.1 ms and 44.8 ms. The cold call after restart was 1,897 ms and included index load. The wrong claims (blocks readers; sufficient to prevent overselling) were not in those passages. The failure started at generation.

No retriever, embedder, or fusion setting was changed.
