# PMI Transcribe

Record talks and meetings in several rooms at once, transcribe them **locally** on one hub computer,
and publish reviewed summaries, verified quotes and transcripts to the chapter's Google Drive.
$0 for software and APIs: Whisper, pyannote and Ollama run on the hub; audio never leaves it for processing.

```
make setup     # once
make dev       # hub on http://<hub>:8000
make test
```

- Volunteer guide (one page): [docs/RUNBOOK.md](docs/RUNBOOK.md)
- Spec: [docs/SPEC.md](docs/SPEC.md) · Decisions: [docs/DECISIONS.md](docs/DECISIONS.md)
