# Optional music, not a default bed

Pulse keeps original speech and source audio. Its soundtrack selector only recommends a track for an identified scene mood or editing format, and only from a dated text-only trend snapshot. It does not fetch songs or treat a trend ranking as a music license. Add a suggested track using the destination app's licensed music controls if the account and intended commercial use are eligible.

For an already authorized local music file, a queue entry may optionally include a `music` object with:

- `mode`: `mix`, or `none` to explicitly prohibit music
- `path`: a local relative asset path; no remote audio URLs
- `sha256`: the exact supplied file digest
- `rights_confirmed`: true
- `cross_platform_commercial`: true when the specific recording may be embedded for those uses
- `rights_note`, `title`, `artist`: specific attribution and authorization details
- `fits`: one or more of holiday, city_night, nostalgia, comedy, celebration, reveal, energy
- `style`: never generic_stock, piano_background, or corporate

For clips, the cue is limited to the spoken intro, never the original excerpt, and is mixed quietly. If it doesn't fit, lacks verification or fails the final media checks, the original draft is retained. Do not put protected music in a public repository. Supply only material you are authorized to use in this project.

`assets/music_trends.json` is a dated advisory seed. Production can read an independently refreshed, metadata-only snapshot from the `pulse-music-trends` branch. Expired and unmatched tracks are ignored. Telegram sends recommendations in a separate edit note, not the copy-ready caption.
