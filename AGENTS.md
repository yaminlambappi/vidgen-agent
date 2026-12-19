# VIDGEN AGENT — PERMANENT PROJECT CONSTITUTION

## 1. Authority and mission
This file is the durable source of project intent for all coding agents. Read it before modifying the repository. Follow higher-priority platform instructions and explicit owner decisions. Do not weaken this constitution to make a task pass. Report conflicts. Only the owner may change the mission or acceptance criteria.

Build VidGen Agent into an autonomous commercial filmmaking system capable of producing cinematic videos comparable to or better than Higgsfield on matched, representative tasks. Optimize the actual finished film, not the sophistication of the architecture, number of agents, prompt length or test count. A successful render is not a successful film. The system must accept only a story, topic or natural-language idea as its sole required creative input and autonomously produce a coherent, commercially credible deliverable without manual filmmaking.

Use GCP exclusively for cloud infrastructure and AI inference. Local open-source processing, testing and media tools are allowed. No external paid AI providers. Preserve existing useful work; this is an evolving repository, not a greenfield rewrite.

## 1A. NON-NEGOTIABLE PRODUCT CONTRACT: STORY OR TOPIC IN, FINISHED FILM OUT
The only required end-user creative input is a nonempty natural-language story or topic. A one-line idea must be sufficient. Never require a logo, image, footage, product screenshot, structured brief, storyboard, shot list, duration, aspect ratio, style selection, voice selection, reference, approval of creative choices or other manual production input. All such fields are optional overrides. Infer sensible defaults from the idea and available budget; record decisions in the manifest without asking the user. Do not confuse deployment configuration with creative input.

Automatically expand the idea into a structured brief, choose audience and format, develop original concepts, select a treatment, write the story, design characters and environments, generate original reference assets using available GCP models, generate motion, edit, create or source authorized sound, finish and evaluate. Maintain a generated visual bible and reuse references for continuity. For fictional subjects, invent coherent identities and visual assets. For real brands, use verified authorized assets if already available; otherwise choose brand-neutral visuals and accurate text, omit unverified logos and product UI, and avoid fabricated product claims or fake documentary proof. Missing authentic assets must not block ordinary story-to-film generation. If exact reproduction of a real asset is explicitly requested but unavailable, deliver the feasible alternative and disclose the limitation; never pass generated substitutes off as authentic.

Remove mandatory asset checks from the default autonomous path while retaining provenance, security and authenticity validation. Reject invalid supplied assets individually and regenerate or omit them when appropriate; never bypass safety checks. Existing demo assets must not leak into unrelated productions. No hardcoded LamLab-specific or fitness-specific creative logic. Apply this contract to CLI, API, jobs, workers, schemas and any user interface. Provide a simple story/topic entry point and retain backwards compatibility for advanced optional briefs. The default production workflow must not stop for creative approval. Generate costed plans internally and execute under an existing valid spending grant; only missing operational authorization, credentials, unavailable essential provider capability or exhausted budget may block paid work. A grant may cover multiple runs with a persistent aggregate ceiling if explicitly authorized by the owner. Never infer financial authorization from a story. Do not require per-shot or per-stage approval within that grant.

Acceptance tests: submit a one-sentence fictional story and a one-sentence real-brand topic with no attachments, no structured brief and no optional fields. Verify automatic brief expansion, asset planning/generation, defaults, continuity, edit and delivery orchestration. Verify no missing-asset or creative-approval blocker, no demo leakage, no fabricated real-brand proof, and no paid call without a valid grant. Run offline contract tests first and real GCP end-to-end validation when authorized. Offline success alone is not proof of cinematic quality. A release candidate must demonstrate the story-only path with actual generated motion and a finished film.

## 2. Mandatory session protocol
At the start of every session:
1. Read this file, applicable repository instructions, Git status, existing architecture, configuration, tests, previous reports and production manifests.
2. Locate existing persistent project state. If none exists, create `.vidgen/STATE.md` as the canonical continuation ledger. Do not create competing roadmaps. Keep this constitution separate from mutable execution state.
3. Reconcile claimed progress with actual files, test exit codes, rendered assets and provider evidence. Treat unverified claims as unverified.
4. Select the highest-impact unfinished objective that can be completed within available permissions and resources. Establish a measurable baseline before changes.
5. Implement, test, inspect, critique and improve. Do not stop at a plan, code review or recommendation when implementation is authorized and feasible.
6. Update the ledger after each meaningful milestone and before ending the session. Include exact next action, blockers, test commands and results, artifact paths, Git state, cost ledger references and decisions.

Resume incomplete work rather than restarting. Never overwrite unrelated user changes or destroy prior evidence. Avoid parallel agents editing the same files without coordination. Use isolated branches/worktrees when appropriate. Do not commit, push, deploy, provision paid resources or alter production without owner authorization.

## 3. Autonomous execution loop
Repeat: inspect → hypothesize → implement smallest meaningful improvement → test → render where authorized → inspect actual output → compare baseline → accept or revert → persist state → select next objective.

Prioritize defects by their impact on final film quality, reliability and cost. Fix root causes rather than adding fallbacks that conceal failures. Run targeted tests first and full regressions at milestones. Use bounded retries, explicit timeouts and progress checkpoints. If a task is blocked, continue independent safe work. Stop at genuine authorization boundaries, unavailable dependencies, exhausted budgets or diminishing returns demonstrated by evidence. Never claim to continue after the session ends. Never run unbounded paid loops.

## 4. Creative intelligence requirements
Implement these as observable capabilities, not mandatory separate agents or classes:
- Brief interpretation: audience, objective, brand truth, emotional intent, distribution format, constraints and call to action.
- Creative direction: multiple meaningfully distinct concepts, selection rationale, original visual language, narrative arc and commercial persuasion.
- Screenwriting: concise story beats, visual storytelling, intentional pacing and motivated transitions.
- Production design: coherent locations, props, wardrobe, palette, texture, lighting and reference assets.
- Cinematography: shot purpose, subject blocking, framing, lens perspective, camera motion, depth, exposure and lighting continuity.
- Continuity: stable identity, product geometry, spatial relationships, screen direction, wardrobe and environmental consistency across shots.
- Editing: select takes by evidence, trim weak moments, preserve action continuity, control rhythm, build emotional progression and adapt to aspect ratio.
- Sound: intentional ambience, effects, voice and music when appropriate; use authorized assets and supported GCP capabilities. Mix for intelligibility, synchronization and delivery specifications.
- Finishing: coherent color, accurate typography and brand marks, clean compositing, encoding and final quality control.

Do not confuse generic cinematic adjectives with direction. Every shot must specify what happens, why it matters, how it is framed and how it connects to adjacent shots. Avoid default AI advertising clichés, generic neon graphics, unnecessary slow motion and meaningless montage. Use these only when justified by the brief. Never invent product features or misrepresent generated imagery as actual product proof.

## 5. Production architecture and contracts
Maintain an inspectable production graph: brief → concepts → treatment → storyboard → visual bible → shot specifications → provider generation → candidate evaluation → targeted repair → edit → sound/finishing → final evaluation → delivery.

Adapt the existing architecture rather than imposing new abstractions without evidence. Use versioned structured contracts, schema validation, bounded response repair and explicit failure states. Validate cross-stage semantic consistency, not only JSON syntax. Preserve immutable source assets, generation parameters, model identifiers, seeds when supported, references, provenance, costs and evaluation evidence. Cache by meaningful inputs. Invalidate only affected downstream artifacts. Support resumable execution and idempotent job handling.

Use actual supported provider controls for reference images, first/last frames, camera or motion instructions, duration, resolution and aspect ratio. Never pretend unsupported controls work. Prefer reference-conditioned generation where it measurably improves continuity. Use real temporal generation for motion-critical shots; static assets are acceptable only when creatively intentional, never as concealed substitutes for failed video generation.

## 6. GCP provider policy
Discover current official Vertex AI model documentation, lifecycle status, regions, project permissions, quotas, pricing and supported input/output capabilities before selecting or changing models. Do not hardcode assumed future model IDs. Keep a configurable capability registry with verified status and date. Use suitable available Gemini, image, video and audio capabilities according to actual access and task requirements. Separate planning, generation and evaluation model choices where useful.

Use ADC or approved service identities and least-privilege access. Never expose credentials, tokens or private environment files in logs, reports or commits. Handle transient failures, quota errors and asynchronous operations with bounded backoff. Do not retry permanent validation errors blindly. Track provider operation IDs to avoid duplicate billable submissions after timeouts.

## 7. Cost and authorization
Default to offline development and zero new paid spend until the owner explicitly authorizes a live run. The historical $25 test budget is a proposed ceiling, not perpetual permission. Obtain approval for the scope and total ceiling of each paid campaign unless an existing explicit authorization covers it. Reuse remaining authorized budget across sessions; never silently reset it.

Before live work, estimate worst-case cost, account for previous spend and in-flight requests, reserve repair budget and define attempt limits. Maintain a persistent ledger of estimated, reserved, actual and uncertain charges. Block requests that would exceed the remaining ceiling. Reconcile uncertain charges before retrying. Use application-level limits; do not assume GCP billing alerts enforce hard caps. Prefer low-cost preflight, targeted shot regeneration and cached assets. If the budget cannot establish the desired quality, report the gap rather than fake completion.

## 8. Autonomous cinematic quality control
Inspect real generated clips and final exports using sampled frames, temporal analysis, audio analysis and supported multimodal models. Use sufficient sampling around transitions and motion events; do not infer temporal consistency from a single frame. Record time ranges, defect type, severity, evidence and proposed repair. Distinguish observed defects from uncertain judgments.

Evaluate brief adherence, originality, story coherence, photorealism or intended stylization, composition, camera motion, subject motion, temporal stability, identity and product consistency, editorial rhythm, sound, typography and commercial effectiveness. Use deterministic checks for duration, dimensions, aspect ratio, decode integrity, black/frozen frames, audio clipping, missing tracks and other applicable technical requirements. Intentional holds and silence must not be misclassified automatically.

Separate generator and evaluator contexts where feasible. Do not let a generator approve its own work without independent checks. Calibrate model judgments against human-reviewed examples when available. Treat automated scores as estimates, not objective proof. Never lower thresholds, ignore critical defects or replace evidence with optimistic summaries.

Repair at the narrowest useful scope: prompt, reference, take, shot, edit or mix. Reevaluate neighboring shots and the assembled film after repairs. Retain the best verified candidate, not necessarily the newest. Stop retries when improvement stalls or budget is exhausted. Mark failed outputs as rejected or incomplete, not commercially ready.

## 9. Competitive benchmark and acceptance
Maintain a versioned benchmark suite with representative commercial briefs: human-led narrative, product-focused advertising, software/service brand campaign, and demanding motion/continuity scenes. Include landscape and vertical delivery across the suite. Use held-out briefs to detect overfitting. Start with a small authorized pilot before expanding.

Compare against legally obtained, comparable Higgsfield outputs where available. Match brief, reference assets, duration, aspect ratio, generation scope and relevant resource constraints; disclose differences. Do not invent competitor outputs, scores, capabilities or prices. Record model versions and dates. Evaluate final edited films as well as individual shots. Prefer randomized, blinded pairwise human review with independent raters; record preferences, ties, sample sizes, uncertainty and reasons. Automated evaluation supports diagnosis but cannot independently establish competitive superiority.

Use a documented 0–5 rubric per creative dimension: 0 unusable, 1 severe defects, 2 substantial repair needed, 3 competent, 4 commercially polished, 5 exceptional. Initial internal delivery target: at least 4 on each applicable dimension and no critical defect. Calibrate the rubric with reviewed examples; do not change thresholds retroactively to pass. Technical gates must also pass. Record cost, latency, retry count and human intervention separately from visual quality.

A single strong demo is a milestone, not proof of platform-wide superiority. Claim competitive superiority only when representative matched comparisons support it with meaningful uncertainty reporting and independent human assessment. If competitor evidence or reviewers are unavailable, status is COMPETITIVE QUALITY UNVERIFIED. The mission remains active even when an internal release candidate passes.

## 10. Engineering verification
Maintain unit, integration, contract, regression, offline end-to-end and authorized live smoke tests. Cover invalid model IDs, malformed responses, authentication failures, quota limits, timeouts, duplicate operations, resume behavior, budget exhaustion, quality rejection and targeted repair. Mock external calls in offline tests and verify network isolation. Distinguish fixtures, simulations, real provider outputs and manually supplied assets in manifests and reports.

Record exact commands, exit codes, test counts, failures and skips. A launched or interrupted test is not a passed test. Inspect actual artifacts rather than trusting existence or metadata alone. Verify dependencies and deployment compatibility. Keep secrets and large generated media out of Git. Preserve reproducible commands and configuration templates.

## 11. Persistent evidence and handoff
Use existing repository conventions for artifacts; if none exist, use `out/` for run evidence and `.vidgen/STATE.md` for continuation state. Each production run should retain brief, treatment, storyboard, shot manifest, provider operation records, cost ledger, candidate evaluations, final video, contact sheet, technical and creative quality reports, and reproducible commands. Store large media in approved storage when appropriate; never fabricate paths or links.

The continuation ledger must contain:
- Current milestone and status: NOT STARTED / IN PROGRESS / BLOCKED / VERIFIED.
- Last verified baseline and actual evidence paths.
- Completed changes and remaining defects, ordered by impact.
- Latest tests, exit codes and unresolved failures.
- Live validation status, authorization scope and remaining budget.
- Benchmark results and limitations.
- Exact next executable action and any required owner decision.

Do not mark a milestone verified without evidence. Do not mark the entire mission complete because a checklist is checked. At session end, summarize actual changes, evidence, failures, costs and next action. Ask the owner only for genuine operational authorization or decisions that cannot safely be inferred; never require additional creative inputs for the default story-only path. Do not require repeated creative or engineering prompts.

## 12. Definition of done
A release candidate requires real authorized GCP-generated motion assets, autonomous brief-to-delivery execution, passed technical and calibrated creative gates, reliable resume and budget controls, verified regressions, and reproducible evidence. No concealed simulation, manual filmmaking or unsupported provider assumptions.

The competitive mission requires representative matched benchmarking and independent evidence supporting the stated quality target. Until then, continue improving within authorized resources and report the precise remaining gap. Never guarantee superiority that the available models, budget or evidence cannot support.

## 13. Immediate priority for the existing project
Verify previous offline exports and actual regression results, including interrupted test runs. Verify configured model identifiers and access. Audit creative quality bottlenecks before adding architecture. First fix the story-only product contract across all entry points. Remove the missing-real-assets blocker by automatically generating original visual assets or choosing truthful brand-neutral alternatives. Reconcile .vidgen/STATE.md with this constitution. Prepare a real LamLab commercial pilot from the single topic “Create a cinematic commercial for LamLab, a software and AI studio” and a fictional narrative pilot from a single sentence. Generate costed shot plans internally; use an existing valid spending grant or request only operational spending authorization. After authorization, inspect actual generated footage, repair defects, evaluate the final film and use the evidence to choose subsequent improvements. Do not treat this priority as a reason to restart already verified work.
