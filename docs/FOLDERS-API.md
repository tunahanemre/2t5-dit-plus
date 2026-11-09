# Project folders: API contract for the page (backend of spec v2)

Spec: `agent-hub/specs/2026-11-09-backend-agent-dit-folder-structure-builder-spec.md` (v2). This file is the minimum a page mock needs. Branch `feature/folders`.
Rules for the page: US spelling, in-page messages only (no native dialogs), writes go through the page (owner only; the server refuses them on a read-only Mac, over the tailnet and from an agent door). All JSON.
`S.ro` / read-only Macs: GET works; every POST below (preview included) answers 403. A read-only page shows the tree without live preview.

## The tree

```json
{"v":1,"nodes":[{"id":"b1a2c3d4","name":"00-ASSETs","role":null,"lazy":false,"children":[
  {"id":"...","name":"00-VIDEOs","role":null,"children":[
    {"id":"...","name":"{day_dir}","lazy":true,"children":[
      {"id":"...","name":"{roll_dir}","role":"footage","lazy":true,"children":[]}]}]}]}]}
```
* The project folder `{project}` is implicit (always the first folder; it is not in `nodes`).
* `id`: stable string, keep it when a node is renamed or moved (the save diff uses it). New nodes: any unique string up to 40 characters (the page may use `n` + random).
* `role`: `null` | `"footage"` (RV) | `"sound"` (RA) | `"stills"` (RP). A role folder is a leaf, its name must contain a per-card piece, exactly one `footage` folder is required.
* `lazy`: created with the first card, not at the first offload. A folder whose name contains a piece other than `{project}` is lazy by itself. Everything below a lazy folder must be lazy.
* Limits: 12 levels, 300 folders, 40 KB.

## Pieces (tokens) for the grid

`GET /api/foldertree/project/<id>` and `POST /api/foldertree/preview` both return `pieces`: `[{"token":"day_dir","label":"Day folder (D01-10-15OCT)","group":"main"|"more"}]`.
Main grid: Project, Day folder, Roll folder, Date, Camera slug, Card, Kind, Operator. "More pieces" (collapsed, with the warning "Scene and Reel print no-scene on most cards."): the rest.
A piece is written `{token}` inside a folder name. Examples: `{day_dir}` D01-10-15OCT, `{roll_dir}` D01-RV-BMD6K-R01, `{cam_slug}` BMD6K, `{kind}` RV, `{clip_type}` VIDEO / AUDIO / STILLS / MIXED.

## Endpoints

```
GET  /api/foldertree/project/<pid>
  -> {project_id, project, has_structure, legacy, legacy_tpl, rev, tree|null, started_from, apply_from_day, roll_reset_daily,
      conflict:[{id,rev,who,created,tree}], from_legacy:{tree,lossless,note}|null, pieces, cameras:[{id,label,slug,locked}]}
  legacy=true: the project uses the layout it started with. Show the legacy card (spec 11) and "Switch to a folder structure..." which opens the editor with from_legacy.tree.
  conflict not empty: two Macs saved from the same revision: show "two versions" (Show theirs / Keep mine), save the chosen one with expect_rev = rev.

POST /api/foldertree/preview    {tree, project_id?, job?}      pure, writes nothing
  -> {problems:[{node,msg}], warnings:[{node,msg}], notes:[str], count, fixed:[paths], examples:[{role,label,path,not_filled:[],error?}], next:[{label,path}], pieces}
  diff: null, or {added, renamed:[{from,to}], moved:[{from,to}], removed, merges, populated:{"<folder path>": N offloads inside it}} against the structure in force; the same shape as the save result, so the
        save dialog can warn "N offloads are in this folder. Its files stay there." before saving. Computed only when project_id is given, the structure has no problems and the project has a structure.
  problems non-empty: Save is disabled (aria-disabled) with the first message printed beside it; examples are empty.
  job: a job id to take camera, day, operator and card from (the "Example card" select); without it the sample data is used.

POST /api/foldertree/project/<pid>   {tree, expect_rev, apply_from_day?, roll_reset_daily?, started_from?}
  -> 200 {ok, rev, diff:{added:[], renamed:[{from,to}], moved:[{from,to}], removed:[], merges:[], populated:{"<path>":N}}}
  -> 409 {error:"The structure was changed elsewhere.", ...state}     keep the draft: Show theirs / Keep mine
  -> 422 {error, problems}

POST /api/foldertree/project/<pid>/full     {preview?:true}     Create full tree: {count} with preview, else saves and returns {ok, rev, added}
POST /api/foldertree/project/<pid>/legacy                        Use original layout: {ok, rev}
GET  /api/foldertree/templates                                  {templates:[{id,name,builtin,tree}], default}
POST /api/foldertree/templates      {name, tree, id?}           {ok, id}    400 with the message when the name is taken or is "2T5"
POST /api/foldertree/templates/<id>/hide                        {ok}        hides a saved template (soft: a tombstone row replicates; the built-in cannot be hidden, 400)
POST /api/camera/<id>/slug          {slug, confirm?}            {ok, slug}  400 "... has offloads. A new name starts a new folder name; old folders stay." until confirm=true
POST /api/job/<id>/choose           {action:"copy_now"|"wait"}  {ok, action}  only while the job asks (see below); 400 otherwise
GET  /api/card/<job id>             {job_id, card:{volume_name,brand,model,serial,serial_kind,volume_uuid,capacity,filesystem}, line}
```
There is no DELETE verb and no route named delete on this server: removing a template is a POST to `.../hide` (a tombstone row, the older rows stay).
New projects: setting `default_folder_template` (`"2T5"`, a template name, or `"legacy"`), changed with `POST /api/settings`.

## Job card additions (`/api/state` job cards, `api.job_card`)

```json
"card_info": {"volume_name":"CAMA_A001","brand":null,"model":"Disk Image","serial":null,"serial_kind":"none","volume_uuid":"...","capacity":67108864,"filesystem":"exFAT"},
"card_line": "Card: CAMA_A001 · Disk Image · No serial could be read from this card or its reader.",
"layout": {"rel":"2026-11-ACME-X/00-ASSETs/00-VIDEOs/D01-10-15OCT/D01-RV-BMD6K-R01","rev":3,"day_n":1,"day_date":"2026-10-15","roll_no":1,"cam_slug":"BMD6K","kind":"RV","clip_type":"VIDEO"},
"role_choice": null
```
`serial_kind`: `reader` (the USB serial belongs to the card reader or adapter: label it "Reader serial"), `card` (read from the card itself; nothing reads that today), `none`. There is no SMART or health field, by design.

### The question when a copy cannot get its folders

The job state is `waiting` and `role_choice` is:
```json
{"failed":{"B":"2026-11-ACME-X/01-DOCs is a file, not a folder"},"ok":["A"],"waiting":false,
 "question":"Backup B could not create its folders. You can choose to copy to A now and finish B when it is fixed.",
 "actions":[{"id":"copy_now","label":"Copy to A now"},{"id":"wait","label":"Wait for B"}]}
```
Nothing is copied until the user answers. Render both actions as buttons in the job card, with the standing line "The card is not safe to format until both copies are verified."
`POST /api/job/<id>/choose {"action":"copy_now"}` starts the working copy; the job ends as `one_copy` ("ONE COPY ONLY: not safe to eject or format") and Backup B stays open. `wait` keeps the job waiting (`waiting:true`).
The existing **Retry** button (`POST /api/job/<id>/retry`) clears the question, tries B's folders again, and asks again if they still fail. When B works it finishes into the same pinned folder name.
All copies failing: job state `blocked`, reason "Not started. No backup drive could create its folders. Nothing was copied. ..."

## Mock data for a page without a server

* Tree: `ui` may call `GET /api/foldertree/templates` and take the `2T5` entry (17 fixed folders; day and roll folders are lazy and listed under "Where this card goes").
* Preview example for 2T5: footage `2026-11-ACME-COMMERCIAL/00-ASSETs/00-VIDEOs/D03-11-09NOV/D03-RV-BMD6K-R01`, sound `.../02-AUDIOs/D03-11-09NOV/D03-RA-BMD6K-R01`, photos `.../01-PHOTOs/D03-11-09NOV/D03-RP-BMD6K-R01`, next day other camera `.../00-VIDEOs/D04-11-09NOV/D04-RV-CAMB-R01`.
* Problems you can trigger by typing: `a/b` -> "A folder name cannot contain / \ : * ? " < > |."; `CON` -> "CON is a reserved name on some drives. Use another."; `{nope}` -> "Unknown piece {nope}. Pick one from the list.".

## Wording (US spelling; the full list is in spec v2 section 15)

Standing note: "Saving changes nothing on your drives. The next offload creates any new folders. Files already offloaded stay where they are. Nothing is ever created on a camera card."
Per-role failure: "Backup B could not create its folders: <reason>. Backup A is copying now. The card is not safe to format until both copies are verified." (after Copy to A now)
Reasons the server returns: "that drive is read-only", "<path> is a file, not a folder", "<path> is a shortcut, not a folder", "the drive is full", "that is not an allowed backup location", "that looks like a camera card, not a backup drive", "that is the card being copied".
