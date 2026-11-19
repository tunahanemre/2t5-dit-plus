# AGENTS.md: operating 2T5 DIT+ from an AI agent

You are reading the manual for AI agents (Claude Code, Codex, Gemini CLI, Cursor and anything else that can run a shell or call HTTP). **2T5 DIT+** is a Mac app that offloads camera cards safely. A person owns it and owns the footage. The plain-language guide is [README.md](README.md).

Read this file fully before you touch anything.

## The ground rules

1. **The person decides the rights.** Reading needs no token. Every write needs a token the person issues themselves on their own Mac. You cannot issue one.
2. **The door is local.** It listens on this Mac only (`http://127.0.0.1:2560`). If the app is closed, calls fail with a clear message.
3. **There is no verb that formats, erases or deletes media.** `volume.format`, `volume.erase`, `media.delete`, `file.delete`, `card.format`, `card.erase`, `drive.format` and `offload.start_without_card` do not exist. Asking for one is refused and logged. Never tell the person you can do it.
4. **Every call is logged.** Done or refused, each call is written to the append-only door log and the audit chain with your agent name, and shown on the Agents tab with Undo where an action can be undone. Say what you changed.
5. **Never touch the person's drives, the data folder or the launchd plist directly.** Go through the door, so the checks apply.
6. **Never print or store your token.** Keep it in the environment (`DIT_DOOR_TOKEN`), never in a file you write.
7. **Read before you write.** Look at the project, day and camera first, change the minimum, then read it back.
8. **Two different things are called slates.** The built-in slate reader is ON by default and runs on this Mac only (nothing leaves it). The slate reading AI is OFF by default: if the person switches it on in Setup, video frames of clapperboards go to their own AI account. Do not switch the AI on for them.

## Get access (the person does this)

```
bin/dit-door issue <your-agent-name> read      # or: full
```

The token is printed once and stored only as a hash. Give it to the agent as `DIT_DOOR_TOKEN`, with `DIT_DOOR_AGENT=<your-agent-name>`.

## Reading

`bin/dit-door read VERB [key=value ...]`, or `GET /api/door/read/<verb>`:

`whoami projects project days cameras drives drives_pending jobs job live verify reports checks running alerts audit group door_log clearance clearances decode gaps sync.card mc.groups names.list locate locate.search locate.settings locate.estimate locate.index`

`sync.card job_id=N` is the sound-sync status of one card (advisory: it never holds up clearing a card), `mc.groups project_id=N [day_id=N]` the multicam groups with their angles and sound lanes, `names.list project_id=N` the track names.

Exit code 0 is ok, 2 is refused or failed.

## Writing (token with `full` rights)

`bin/dit-door act VERB '{"json":"args"}'`, or `POST /api/door/act`:

`project.create project.rename day.create day.rename camera.expect expect.set drive.assign report.build job.second_copy job.reverify clip.poster slate.claim slate.fill slate.skip names.set mc.regroup mc.release locate.set locate.analyze locate.run locate.pause locate.resume locate.stop locate.schedule`

`names.set` renames a sound channel, camera angle, camera channel or multicam group (a row on the record, never a change to a media file; `name ""` resets it). `mc.regroup` makes a person's multicam group, `mc.release` hands it back to the automatic grouping. Every one is stamped `via door:<agent>` on the audit chain.

These are privileged. They need a token with `full` rights; use them only when the person asks: `report.delete report.restore project.delete project.restore project.purge setting.set drive.eject drive_copy.unlock drive_copy.lock card.clearance clearance.withdraw gap.explain gap.reopen group.invite group.revoke group.rotate`. `setting.set` changes one named setting of this Mac (key and value from a fixed list in the verb's error text) and writes an audit line with your agent name. An agent can never sign a card off: `card.clearance` always answers 409 and writes nothing, a person signs in the 2T5 DIT+ window. Read the warnings with `clearance`, tell the person, and let them sign. Withdrawing a clearance and explaining a gap are recorded as entered by the agent. A deleted report or project is hidden and its files are kept in a `_deleted` folder, and the answer carries an undo; `drive.eject` is refused while a copy or check uses that drive.

`project.purge` (args `{ids: [...], include_live?, old_alerts?, stale_drives?}`) removes projects for good on THIS Mac, with their days, jobs, files, clips, reports and alerts, and tells the sync never to bring them back. It is privileged and for the `dit` token only. It works only on soft-deleted projects (Setup, Deleted) unless `include_live` is true; run it on each Mac. A restore point and a JSON of every removed row are written first. It never touches a file on any drive.

A token with `read` rights is refused on every write verb.

## Finding objects in clips (the object finder)

An optional background pass looks at sampled frames of each clip (from the player proxy or the verified copy, never the card) with a model on this Mac and stores labels and boxes per clip. It only exists when the person has added a model folder and switched it on; otherwise every verb below says so. Results are AI-estimated and not verified: a missing label means "not found", not "absent". Nothing here writes media, reads a card or sends a frame off this Mac.

Reading (no token): `locate` (state, coverage, backlog), `locate.search q="steering wheel" [project=N]` (clips whose analyzed frames contain the label; colors are not indexed), `locate.settings [project=N]` (labels, frame interval, near-duplicate skip, schedule, model status), `locate.estimate [labels=full|standard|basic|custom] [groups=A,B] [every=1] [dedupe=on|off] [project=N]` (work per hour of footage on this Mac and the current backlog, from the one formula; no model call), `locate.index [project=N]` (project object index: clip counts per label, slate and color chart flags, coverage and standalone HTML; `bin/dit-locate report [--project N] [--html FILE]`).

Writing (token with `full` rights, all audited): `locate.set {labels, groups, phrases, every_s, dedupe, project_id?, default?}` changes this Mac's default or one project's override (`default: true` with `project_id` returns the project to the Mac default; a change applies to clips not yet started), `locate.analyze {clip|clips, labels?, groups?, phrases?, every_s?, dedupe?, quick?, reanalyze?, dry_run?}` analyzes or re-analyzes clips now with settings for that run only, `locate.run {project_id|day_id|job_id, reanalyze?, confirm?}` queues a project, day or job (without a scope it starts the queue; `reanalyze` counts the clips with other settings first and starts only with `confirm: true`), `locate.pause`, `locate.resume`, `locate.stop` (stop keeps what is done), `locate.schedule {mode: any|hours|manual, hours: [{from, to, days}]}` sets this Mac's schedule. A refusal says what to do next; do not retry it unchanged. The command line is `bin/dit-locate`.

## The calculator (no server, no token)

```
bin/dit-calc library | cameras | formats | rate | plan | check
```

Add `--json` for machine output. It reads the bundled codec data directly and works offline. A rate marked "estimated" is scaled from a published row and is never presented as verified.

## If something is wrong

- Server does not answer: `GET /api/health`. If it is not ready, say what it reports.
- A clip says "needs decoder": the person adds the RED or ARRI decoder from Setup. You cannot install it for them.
- A drive banner asks whether a new drive is a card: only the person answers.
- Never retry a refused call blindly. Read the reason.
