# CE to Cloud migration

This tool moves one Plane Community Edition (CE) workspace to a Plane Cloud workspace. It reads CE through the API, prepares Cloud, produces one CSV per project for the owner to import in the Cloud web UI, then restores through the Cloud API what the CSV cannot carry. A last step compares Cloud with the CE snapshot and writes a report.

Cloud's own CSV importer creates the work items. The tool never creates or deletes work items, and it never writes to CE.

Every command is `python -m plane_toolchain.migrate <command>`, also exposed as `mise run migrate:<command>`. Pass arguments after `--`, for example `mise run migrate:verify -- --project PROJ`. The examples below use `PROJ` as a placeholder project identifier.

## Configuration

Credentials and endpoints come from the environment only. The tool never prints or stores a key.

| Variable | Used by | Meaning |
| --- | --- | --- |
| `PLANE_CE_URL` | `export`, `backfill`, `verify` | CE base URL (HTTPS). Backfill and verify use it only to recognise CE links. |
| `PLANE_CE_WORKSPACE` | same | CE workspace slug. |
| `PLANE_API_KEY` | `export` | CE API key. Read access is enough. |
| `PLANE_CLOUD_URL` | `setup`, `backfill`, `verify` | Cloud API base URL. Defaults to `https://api.plane.so`. |
| `PLANE_CLOUD_WORKSPACE` | same | Cloud workspace slug. |
| `PLANE_CLOUD_API_KEY` | same | Cloud API key. |
| `PLANE_CLOUD_API_KEY_2` | same | Optional second Cloud key. Each key has its own rate-limit budget, so a second key raises throughput. |
| `PLANE_MIGRATION_DIR` | all | Data directory. Defaults to `.agent-state/plane-toolchain/migration` in the checkout. |

## Data directory

The data directory holds the full CE snapshot (work items, comments, Pages, member emails), the generated CSVs, the ID mapping and the report. Treat it as private.

- It is created with mode `0700` and every file with `0600`, written atomically.
- It contains a `.gitignore` that ignores everything, and the default location is already ignored by the repository. Never commit it, attach it to a ticket or copy it to shared storage.
- Layout: `snapshot/` (CE data), `csv/<IDENT>.csv`, `state.json` (CE to Cloud IDs, the resume record), `report.md` and `report.json`.

Delete it when the migration is accepted:

```sh
rm -rf "${PLANE_MIGRATION_DIR:-.agent-state/plane-toolchain/migration}"
```

Do this only after the cutover, because `state.json` is what makes `backfill` and `verify` resumable. Deleting it loses the CE to Cloud mapping and the identifier map.

## Run order

Steps marked **owner** need the workspace owner or admin (UI access, or a decision). The rest run from this checkout.

1. **Freeze CE writes and back up CE (owner).** Stop edits in CE and take a full backup. The snapshot is a point in time; later CE edits are not migrated.
2. **`export`.** Reads the CE workspace into the snapshot, project by project. `export --project PROJ` limits it to one project. A rerun refreshes the snapshot.

   ```sh
   mise run migrate:export
   ```

3. **CE UI JSON export (owner), then `import-archived`.** The CE API does not return archived work items. In the CE web UI, export the workspace as JSON, download the zip, and import it:

   ```sh
   uv run --locked python -m plane_toolchain.migrate import-archived --zip PATH/TO/export.zip
   ```

   Imported archived items carry a `PROJ-n` identifier and are matched to Cloud like any other item. Skip this step and the later steps report `archived_not_imported`; archived items are then left out of the CSVs.
4. **`inventory`.** Prints what exists per project, so the owner can see scope and gaps before changing Cloud. It also writes the inventory to the data directory.

   ```sh
   mise run migrate:inventory
   ```

5. **Invite missing members (owner).** `inventory` shows the CE members, and `setup` matches them to Cloud members by email. Invite every CE member who needs access to the Cloud workspace, using the same email address as in CE. People who are not invited cannot be assigned; their assignments are dropped and reported (accepted loss).
6. **`setup`.** Creates in Cloud the projects, states, labels, cycles and modules, and matches members by email. It refuses to proceed when a project identifier already exists in Cloud. `setup --project PROJ` limits it to one project.

   ```sh
   mise run migrate:setup
   ```

7. **`csv`.** Writes `csv/<IDENT>.csv`, one per project, in the column layout of Cloud's importer. Each description ends with a `[ce:<id>]` marker line; `backfill` uses the markers to match Cloud items to CE items, then removes them. `csv` refuses a project that `setup` has not fully mapped.

   ```sh
   mise run migrate:csv
   ```

8. **Import each CSV in the Cloud UI (owner).** Import `PROJ` first as a pilot, as one import per project, and never import a file twice. A second import creates duplicates, and `backfill` stops on a duplicate marker. Then check the pilot:

   ```sh
   mise run migrate:backfill -- --phase match
   mise run migrate:verify -- --project PROJ
   ```

   `match` only reads Cloud and records which Cloud item belongs to which CE item; it reports unmatched items. At this point `verify` still shows description, comment, link, relation and Page differences, because `backfill` has not run. It also reports `ce_marker` mismatches, because the `[ce:]` marker is still in each description until the descriptions phase runs; this is expected at this stage. Name, state, labels, assignees, priority, dates and cycle and module membership should already match. If the pilot is wrong, fix the cause before importing the rest. After that, import the remaining CSVs.
9. **`backfill`.** Restores through the Cloud API what the CSV cannot carry, in this order: match, descriptions (rewritten for Cloud), parents, archive, modules, comments, links, relations, Pages. `--project IDENT` limits it to one project and `--phase NAME` to one phase.

   ```sh
   mise run migrate:backfill
   ```

10. **`verify`.** Compares Cloud with the snapshot and writes the report (see below).

    ```sh
    mise run migrate:verify
    ```

11. **Cutover (owner).** Once `verify` passes, or every mismatch is explained, point people at Cloud and retire CE. Deploy and health-check steps for your own tooling are outside this tool.

`status` prints the mapping counts in `state.json` at any time.

## Resume and reruns

- `state.json` records each finished object after its write succeeds. A rerun skips finished objects, so an interrupted `setup` or `backfill` continues where it stopped.
- A failed object is recorded and the phase continues. The command exits non-zero at the end. Rerun it to retry only the failures. A 401 or 403 stops the run at once.
- Comments, Pages and other created objects carry an external id, so a crash between a write and its record is repaired on the next run by adopting the existing object.
- `export` and `csv` can be rerun; they overwrite their own output.

## Rate limits

CE calls run at 60 requests a minute and Cloud calls at 600, with waits for `Retry-After` and rate-limit headers. A large workspace takes a while; a second `PLANE_CLOUD_API_KEY_2` adds budget. The tool refuses unreasonable server-requested waits.

## Verify and the report

`verify` makes only GET requests. For every mapped work item it compares with the snapshot: name, state, labels, assignees, priority, start and target dates, parent, archive state, a digest of the description after rewriting, the counts of comments and links, relations, and cycle and module membership. For every Page it compares name, a digest of the body and archive state. It flags any Cloud HTML that still holds the CE host or a leftover `[ce:` marker.

Tolerances: dates compare the day; description and Page digests ignore markup and whitespace; unmapped people and labels are skips, not mismatches; extra Cloud comments, links and relations do not count against a match.

`verify --project PROJ` limits the check to one project. The command prints only counts and a PASS or FAIL line, and exits non-zero on any mismatch.

It writes `report.md` and `report.json` to the data directory, with:

- counts per project
- every mismatch (kind and a short detail, never content) and every skip with its reason
- the CE `PROJ-n` to Cloud `PROJ-n` identifier map, because Cloud numbers items afresh
- the known losses

Read `report.md` before cutover and keep the identifier map if people refer to old ticket numbers.

## Known losses

Accepted, not migrated:

- `PROJ-n` identifiers: Cloud numbers afresh (see the identifier map in the report)
- attachments
- embedded images: replaced with a placeholder line in the description
- estimates
- views
- intake
- activity history
- reactions
- subscribers
- people without a Cloud account: dropped from assignees and created-by
- comment authors and times: kept as a line of text in each comment, not as metadata
