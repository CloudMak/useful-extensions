# ProjectMigration (PipelineService module): the Resolve side of moving/renaming pipeline folders.
# A migration (made by a one-off script after it moved the folders on disk) lies in
# Plugins\ProjectMigration\Migration.json: {"Projects": [{"Old", "New", "PmFolder", "MoveTo"}], "Paths": [[old, new]]}.
# "ProjectMigration.lua" asks for it (MIGR_REQ); the answer lists the projects and the path prefixes. Lua opens every
# project, re-points its media pool clips from the old folders to the new ones (ReplaceClip), renames the project,
# saves it and reports MIGR_DONE with a summary; the job is then kept as Migration.done.json.
import os

import pipeline_core as core

PREFIXES = ["MIGR"]
TITLE = "ProjectMigration"


def job_file():
    return os.path.join(core.Paths.plugin_dir("ProjectMigration"), "Migration.json")


def handle(svc, kind, parts):
    # MIGR_REQ id | MIGR_DONE id summary
    if kind == "MIGR_REQ":
        job = core.read_json(job_file())
        if not job.get("Projects"):
            core.answer(parts[1])
            return svc.show_message(TITLE, "No pending migration (" + job_file() + ").", error=False)
        core.answer(parts[1], {
            "j": core.records((p["Old"], p["New"], p.get("PmFolder", ""), p.get("MoveTo", "")) for p in job["Projects"]),
            "m": core.records(job.get("Paths", [])),
        })
    elif kind == "MIGR_DONE":
        summary = "\n".join(p for p in parts[2:] if p)
        core.log("migration done:\n" + summary)
        if os.path.isfile(job_file()):
            os.replace(job_file(), job_file().replace(".json", ".done.json"))
        svc.show_message(TITLE, summary or "Done.", error="FAIL" in summary)
