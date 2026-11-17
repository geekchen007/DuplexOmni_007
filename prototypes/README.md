# Signal Desk HTML samples

These pages are the live frontend for the FastAPI backend. Start the project
from the repository root and open <http://127.0.0.1:8000/>.

Recommended review:

1. `index.html` — whole production chain and active exceptions;
2. `task-console.html` — batch recipe, source switch, event quotas;
3. `recording-room.html` — task context, user microphone capture, preview and track import;
4. `qa-workbench.html` — event-first dual-track inspection and revision lock;
5. `release-compiler.html` — release gates, coverage, split isolation, package.
6. `guide.html` — recording, track import, synthesis, review, release and FAQ.
7. `hybrid-room.html?task=<id>` — real human/AI turns, manual overlap controls, playback logs and dual tracks.

Do not open the pages with `file://`; live data, model calls and audio require
the backend origin.

Start the backend:

```powershell
.\run.ps1
```

The implementation design is in `../docs/data_pipeline_solution.md`; upstream
references and licenses are in `../opensource/README.md`.
