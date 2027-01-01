# Roadmap

- [ ] **Phase 1: production engine.** Built and tested with placeholder audio.
  - [x] Message validation, layout, three templates, four animation modes
  - [x] ElevenLabs client, timestamp conversion, cache, monthly limit (tested against mocked replies)
  - [x] Background music under the narration
  - [x] H.264/AAC export, technical and visual validation, CLI, tests
  - [ ] First real ElevenLabs narration: confirm voice, sync and pauses by ear
  - [ ] Owner review of visual and audio quality. **Later phases wait for this.**
- [ ] **Phase 2: YouTube.** OAuth, channel confirmation, private resumable uploads, metadata, scheduling
- [ ] **Phase 3: Telegram.** Submissions, video previews, approval buttons, notifications
- [ ] **Phase 4: persistent scheduling.** Content queue in SQLite, job states, retry and recovery, duplicate protection
- [ ] **Phase 5: dashboard.** FastAPI, calendar, templates, diagnostics
- [ ] **Phase 6: deployment.** Docker, persistent storage, health checks, end-to-end tests

Ideas for later: multi-note videos for long messages, simulated pen strokes, more speech
providers with a separate aligner.
