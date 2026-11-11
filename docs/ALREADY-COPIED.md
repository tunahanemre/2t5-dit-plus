# Already copied: warn and stop

The cause: after job 798 was done and verified, the card tile still offered
"Copy this card" (the card was held as awaiting_copy by the re-plug path), his click went to `copy_card` -> `_on_card`, and `find_job_for(v)` ignores finished jobs, so a
new job (roll R02) was made. The existing duplicate switches (`allow_duplicates`, default on) let the engine copy everything again.

## Rule (server side, every path)
A card already copied and verified in the SAME project (volume UUID, or reader serial + label when a UUID is missing; every file of the card present in an earlier job
that is `done`, with both copies complete and every file checksummed and verified on A and B) is never copied again:

| Path | What happens |
|---|---|
| plug-in, `card_start` auto | `_on_card` -> `_already_stop`: no job, the card is held with `already_copied` |
| plug-in, `card_start` ask | same: no `awaiting_copy`, no Start button, no "Card ready" panel |
| his click (`POST /api/drives/<key>/start`) | `copy_card` refuses with HTTP 400 and the sentence |
| restart / re-plug / limbo restart / `_run_start` | all go through `_on_card`: stopped |
| door | no verb starts an offload; `job.second_copy` only finishes the missing copy of the SAME job |

The sentence: "This card is already copied (11 Nov 14:38) to Copy A <drive> and Copy B <drive>, verified. Nothing was copied."

A card with an open job (re-plug while the job finishes) is resumed, not stopped. The same card in ANOTHER project is allowed.

## Copy again
`POST /api/drives/<key>/copy-again {reason, mount}`, the person's click only (page token). Needs a typed reason (3+ characters). Makes a new roll; the reason is kept in the
job's `guess_json.copy_again_reason` and the audit line `copy_again`. The tile shows "Copy again" (second step, inline reason field) and "Eject card".

## New files on a card
When some files are covered by an earlier offload and others are new, the job is made as the next roll with `guess_json.partial_of` and only the new files are copied
(engine.plan drops what the earlier verified job holds). The tile and the Earlier offloads row say: "Only the N new file(s) were copied: the rest of this card is already in R01."

## A duplicate that exists anyway
`dupcard.duplicate_info(job)` marks a later job of the same card whose files an earlier verified job holds, made without a recorded reason: "Duplicate copy of R01 (job N)", or
"Unfinished duplicate copy of R01 (job N)" when it never finished. Marked only; nothing is deleted by itself.

Button "Remove this unfinished duplicate" (`POST /api/job/<id>/discard-duplicate`, his click only):
1. refused while the job is running;
2. `dupcard.audit` hashes every file of the original on BOTH copy drives and compares with the checksums on record (and with the duplicate's own); any problem refuses, nothing is removed;
3. `dupremove.discard_folder` removes the duplicate's folder on each drive (the only deleting code in DIT+ besides scratch.py; exempt from the static scan, pinned by tests);
4. the job becomes `cancelled` with reason "Removed duplicate of R01 ..."; audit lines `duplicate_discard_started` / `duplicate_discarded` / `duplicate_discard_refused`.

## Titles
Card titles show the card's own name, no "card-" prefix (new labels are not prefixed; old stored `card-<name>` labels are displayed without it).

Tests: `tests/test_already_copied.py` (real disk images).
