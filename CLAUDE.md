# Notes for working on this repo

## Strength is parked

Player strength (the 1–10 estimate) is not used right now. Everything that
mentions it — the `strength` fields on players, people and registrations,
`SHOW_STRENGTH` in `tt/static/app.js`, `ASK_STRENGTH` in `tt/static/site.js`,
the matchmaker's strength tolerance, the directory's remembered number — is
kept only for future use. It stays stored, but no UI asks for it or shows it
(`SHOW_STRENGTH`, `ASK_STRENGTH`) and nothing pairs, seeds or draws on it
(`USE_STRENGTH` in `tt/formats.py`).

When designing or changing anything: do not build new features around
strength, do not surface it in new UI, and do not treat its absence as a bug.
Keep existing plumbing intact so it can be switched back on later.

## Design decisions are rendered, never sketched

Anything a person sees — the phone page, the wall, the desk, the console,
the posters — is decided on real renders of the real app, not on mockups.

- Build the proposal in the actual page (on the branch, not merged), with
  realistic data from a sandbox evening, and screenshot it at the size it
  is used at: 390 px wide for phones, 1920×1080 for the wall.
- Before showing anything: look at every screenshot yourself, fix what is
  off (alignment, overflow, wrapping, spacing, wording, language mix,
  states that look broken or empty), render again, and repeat until it is
  clean. Show every state the decision covers, not just the happy one.
- Only then present it for a decision, and only implement for real (tests,
  commit) once it is approved.
- Never present hand-drawn HTML, wireframes or descriptions as a basis for
  a design decision.
