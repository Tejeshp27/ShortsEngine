# Streamer clips decisions

These are the standing choices after the December 2026 restart. See
[project history](archive/PROJECT_HISTORY.md) for earlier experiments.

## Owner decisions

- Focus on approved streamer recordings. News production is retired. Twitch
  listing discovery and autopilot are off. Keep scheduled publishing in dry run.
- Manual Post requires review. YouTube is public. TikTok goes to the inbox.
  Credit the streamer and known clipper in the post text. Keep the overlay off
  and the context line visible throughout. Count acceptance after all deliveries.
- Pause new recordings and drafts at 40 waiting per channel. Allow existing
  recordings to finish. The combined daily spending limit is $2 per UTC day.
- Use approved public live streams and authorized imports. Count live chat
  anonymously. Keep the personal information and music checks enabled and
  preserve the existing settings for speech and adult-content checks.
- Use stacked gameplay except for fixed profiles. Camera-only parts (a streamer
  at their desk or IRL with nothing on screen) show the whole picture, not a
  face crop (owner, 2026-12-20). DDG streams a room camera, so DDG always shows
  the whole picture. Keep IShowSpeed in full view. Only the owner can approve a
  new webcam box.
- Choose models by benchmark. Keep ranking profile v4 with v3 available for
  rollback. Review real edits and reasons before changing selection. Freeze a
  fresh taste set after 100 new decisions with reasons.

## Engineering safeguards

- Keep supervisor housekeeping inside the supplied root. Tests use isolated
  credentials and folders. Preserve fixture imports and tests/conftest.py.
- Check permissions again at render and delivery, including calls whose return
  value is unused. Match the platform and login together.
- Keep audio event data used by the moment benchmark. Preserve the golden
  sources and run the golden suite after detection, layout or rendering changes.
- Keep [autopilot safety work](AUTOPILOT_PLAN.md) as a prerequisite for activation.
  A re-cut interrupted before completion needs another render.

## Permissions

Dates are the owner's recorded confirmations. Update this table and the channel
configuration together. On 2026-12-22 the owner confirmed having written permission from
every streamer listed. The original dates and screenshots are still to be added. The live configuration determines eligibility, including
disabled sources and revocations.

| Streamer | Platform | Permission date | Enabled |
|---|---|---|---|
| kaicenat | twitch | 2026-11-17 | Yes |
| adinross | kick | 2026-11-17 | Yes |
| stableronaldo | twitch | 2026-11-17 | Yes |
| adapt | twitch | 2026-11-17 | Yes |
| marlon | twitch | 2026-11-17 | Yes |
| lacy | twitch | 2026-11-17 | Yes |
| jasontheween | twitch | 2026-11-17 | Yes |
| silky | twitch | 2026-11-17 | No |
| ishowspeed | youtube | 2026-11-20 | Yes |
| ddg | twitch | 2026-11-20 | Yes |
| notquitelikedub | twitch | 2026-11-20 | Yes |
