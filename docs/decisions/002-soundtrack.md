# 002 Verify the encoded soundtrack before picture assembly

## Evidence

At revision `810dad4`, two 30-second regression renders measured −12.59 LUFS and −0.79 dBTP. The final WAV measured −12.57 LUFS and −1.25 dBTP. The same scan predicted −13.73 LUFS and −2.29 dBTP for another normalization pass. The verifier used the prediction and skipped loudness validation. Each export then encoded that WAV independently.

## Decision

Use FFmpeg's `input_i`, `input_tp` and `input_lra` for every measurement. Reject missing or nonfinite values. Preserve the raw mix. Adjust gain and oversampled limiting from that source for at most four passes. The default WAV targets are −14 ± 0.5 LUFS and below −2 dBTP.

Encode a shared AAC file, decode it and check the delivery limits of −14 ± 1 LUFS and below −1 dBTP. Allow one corrective encode from PCM. Only replace the saved AAC after it passes. Stream-copy that track into the picture exports. Measure each completed file independently. Report the encoded checks and per-export levels in `quality_report.json`. Artistic approval still requires independent evidence.

## Recovery and rollback

The existing SQLite snapshot now records a `soundtrack` event, a hash of the production, creative dependencies, request, mode and relevant audio settings, and content hashes for the AAC file and requested stems. The renderer can reuse that mix after a picture interruption. A changed live mix blocks reuse pending reconciliation. Simulation can rebuild a damaged mix locally. Changing a picture selection preserves the timed mix. Changing the underlying treatment invalidates it.

On resume, older simulation exports without encoded checks move to `revisions/` before finishing from the verified shots. Older live deliveries lacking these checks require reconciliation. No database schema migration is needed. For rollback, run the earlier code against a separate copy of the original simulation directory. Keep the associated grant and production journal intact for paid jobs.

[ADR 003](003-audio-sources.md) covers recovery of speech and music before this checkpoint. A crash without durable response bytes may still require reconciliation. The implementation does not establish live provider quality or billing.
