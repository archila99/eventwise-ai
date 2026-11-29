# Citation validation

Checked on the third live answer (conversation "Concurrency retest 2", request `3ffa7d6c70a1`). Existence and support are separate.

| Marker | Locator | Exists | Supports the sentence it is attached to |
|---|---|---|---|
| S8 | p. 266, Preventing Lost Updates | Yes | The `FOR UPDATE` sentence matches the passage. The later optimistic-control sentence does not; that passage tells the reader to think about application logic. |
| S2 | p. 266, Preventing Lost Updates | Yes | Same section. The passage is the game-rules example, used loosely for "prevents lost updates". |
| S5 | p. 266, Preventing Lost Updates | Yes | The source shows `FOR UPDATE` and then a comment to check that the move is valid before updating. This supports "the lock is not the business check". |
| S4 | p. 540, The End-to-End Argument | Yes | The passage is an insert plus an account update in one transaction. The answer cites it for the missing counter predicate. The coordination point is in the passage and was not stated. |
| S7 | p. 248, The Meaning of ACID | Yes | The atomic increment sentence matches. |
| S1 | p. 273, Write Skew and Phantoms | Yes | The booking example locks rows, then checks for overlaps. Matches the materialising-conflicts alternative. |
| S11 | — | No | Removed. Warning stored: `Removed citation markers that did not match any source: S11.` |

Deleted documents were not part of this question. The scope filter was document 77 only. Historical citations from the removed primer were not re-checked in this pass.

The answer's own conclusion that the statements are not sufficient is not carried by a quotation. It follows from the pasted `UPDATE`, which has no predicate on the counter. The model marked that sentence with S4. Treat that marker as a weak citation.
