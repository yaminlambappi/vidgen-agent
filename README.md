# VidGen Promo

Render a 15- or 30-second promotional video with client media, timed narration,
licensed music, burned-in captions, and a branded CTA. The CLI and API use the
same promo renderer.

## Run locally

Install Python 3.11+, FFmpeg with libass, and eSpeak NG. Install fontconfig and
Noto fonts for scripts outside the bundled Inter font's coverage.

```bash
python -m pip install -r requirements.txt
python -m vidgen.cli promo --brief examples/coffee_shop.json --out out/
```

Simulation is the default. Add `--simulation` to force it locally regardless of
your deployment environment. It uses local speech, the original demo artwork or
your supplied assets, licensed music, and the full timing, compositor and media
checks. The three portfolio briefs describe fictional brands and use reserved
`.example` destinations. Their original artwork, logo designs, and music were
generated locally by [scripts/make_demo_media.py](scripts/make_demo_media.py).

## Brief

See [examples/coffee_shop.json](examples/coffee_shop.json) for a complete brief.

- Provide `business_name`, `product_or_service`, `offer`, `target_audience`,
  `tone`, `cta_text`, and at least one of `cta_url` or `cta_phone`.
- Provide a logo file, three `brand_colors` (`primary`, `secondary`, `accent`),
  and 1–8 sharp product, staff, or location photos. Photos need a short edge of
  at least 480 px and a long edge of at least 720 px. Up to eight clips may be
  supplied. CLI paths in a brief are relative to the JSON file.
- Optional `language` is a locale such as `en-US`. Choose `duration` of 15 or
  30 seconds and one or more `aspect_ratios` from `9:16`, `16:9`, and `1:1`.
  The defaults are 15 seconds and vertical.
- Optional `voiceover_lines` supplies approved copy for the hook, problem,
  solution, proof or offer, and CTA. Keep the hook to about four words and aim
  for around 2.3 words per second across the whole ad. Optional `headlines`
  supplies five approved on-screen lines of up to six words each.
- To pass fields directly, see `python -m vidgen.cli promo --help`. Flags
  override the corresponding brief fields.

The output directory contains the requested `final_9x16.mp4`, `final_16x9.mp4`,
or `final_1x1.mp4`, plus `thumbnail.jpg`, `captions.srt`, `contact_sheet.jpg`,
`plan.json`, `cost_report.json`, and `qa_report.md`. The plan includes actual
frame-derived cut times and narration offsets. The QA report records visual
sources, rubric scores and any warnings. An output with unresolved local checks
is returned alongside its warnings for review.

## Paid workflow

Set both `FILM_MODE=production` and `ALLOW_REAL_GENERATION=true` to enable paid
model calls. Gemini plans the ad and reviews raw frames. The renderer starts
with client media and uses code to draw words and branding. Gemini 3.5 Flash
and Gemini 3.1 Flash Image default to the US multi-region, with Veo in
`GOOGLE_CLOUD_LOCATION`. Veo can animate
approved first frames after usable timed cloud narration is available. A
secondary b-roll beat can use text-to-video as a final option. Failed takes
get up to two targeted retries before the renderer uses still motion.

Cloud TTS tries Chirp 3 HD first and aligns the exact script with
Cloud Speech-to-Text word offsets. If alignment fails, the full read uses
a timepoint-capable voice or local speech if needed. QA identifies the voice source. The edit protects the
first two seconds and a minimum two-second end card, uses narration time to
fit the other beats, and can snap nearby cuts to the music beat. The mix
targets −14 LUFS with headroom for AAC encoding and ducks music by 12 dB.

Cloud spend is checked before every paid attempt, including provider retries.
Defaults are 12 Gemini calls, 16 image calls, 8 Veo clips, 14 TTS calls, and a
strict USD 15 job ceiling. Reservations are conservative estimates rather than
billing receipts. Set model-specific reservation rates before changing models
or resolutions. Storage and compute costs are billed separately. Approved
storyboards, keyframes, and takes use a versioned GCS cache keyed by brief,
assets, and model settings.

Provider pricing. [Gemini platform](https://cloud.google.com/model-garden/pricing)
[Cloud Text-to-Speech](https://cloud.google.com/text-to-speech/pricing), and
[Cloud Speech-to-Text](https://cloud.google.com/speech-to-text/pricing).

## API

Run with `VIDGEN_API_KEY=<secret> uvicorn main:app`. Send the brief as JSON
with an `Authorization: Bearer <secret>` header. API media must be image/video
base64 data URLs or objects under `gs://<configured-bucket>/inputs/`.
The API accepts up to 18 MiB of encoded inline media per request. Use bucket
inputs for larger assets.

```bash
curl -X POST http://localhost:8000/generate \
  -H "Authorization: Bearer ${VIDGEN_API_KEY}" \
  -H 'Content-Type: application/json' \
  --data-binary @api-brief.json

curl -H "Authorization: Bearer ${VIDGEN_API_KEY}" \
  http://localhost:8000/jobs/<job_id>
```

`POST /generate` returns HTTP 202 with a job ID. Poll the job for `queued`,
`running`, `completed`, `completed_with_warnings`, or `failed`. The default
limit is four accepted submissions per minute. The local API provides
authenticated download URLs and holds status in the running API process.
Cloud Run dispatches an independent worker and stores state, outputs, and the
shared rate counter in Cloud Storage. See
[scripts/iam_requirements.md](scripts/iam_requirements.md) before deploying.

## Tests

```bash
python -m pytest -q
```

The suite includes the unchanged sci-fi regression behavior through its
legacy module, plus promo schema, timing, budget, crop, visual QA, API, and
end-to-end simulation checks.
