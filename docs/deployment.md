# Deployment and recovery

**For a v2 recipe change**, follow the [agent runbook](recipe-runbook.md) and [field reference](recipes.md). A prepared model or placement change uses the deployed controller. Read the target host's `.state/AGENTS.md` when present. Older inventories, group-based layouts, workspace provisioning and migration examples below describe earlier deployments. Check current choices with `runtime list`.

The source repository is now `ai-runtime`. Existing production paths and the `local-ai-runtime` container/Compose project remain intentional compatibility names. Read [rename compatibility](renaming.md) before changing an existing Git remote; the first update must use the remote accepted by the deployed updater.

## Initial staging: no production service changes

No configuration bodies are in this repository: a machine keeps its bodies in its own `profiles_dir`, and its own `registry.json` beside them says which of them it offers, in the order it wrote them. `runtime registry` prints that answer for the box it is run on, and a box is the only place the question can be asked. As this was written (2026-10-29) Rosalina offers `qwen27b-q8-pair` and `qwen27b-q6k-pair` (160K, each naming the abliterated Q6_K model at 96K beside its own), the solo `flash-next-strata-solo-thinking-recovery-cache` (256K, one model across all four text GPUs) with `flash-next-strata-solo-thinking-recovery` beside it -- the same launch with the parked-conversation cache off, one switch away for a rollback — and the two-card `flash-next-strata-two-card-iq4-xs` and `flash-next-strata-two-card-iq3-s` (256K, the daytime pair). Its 512K `flash-next-strata-solo-thinking-recovery-cache-yarn` is retired by that machine, on 2026-10-29, in favour of `flash-next-strata-solo-thinking-recovery-cache`, and the row naming that is in Rosalina's record. Daisy offers four `*-daisy` configurations and has never renamed or retired one. The configurations were renamed and consolidated on 2026-10-07, renamed again on 2026-10-15, and cut from five Strata configurations to two on 2026-10-18, after the two levers the five offered had been measured on this box. The [README](../README.md#historical-configuration-examples) maps the old names, and history below keeps the names in effect when it was written. The initial migration from the legacy primary deployment is complete. Its legacy `daytime` and `daytime-27b` configurations are retired, so `scripts/migrate.sh prepare` now refuses before writing private state.

Run on Rosalina as the existing deployment user after the repository is published:

```sh
git clone https://github.com/astigmatism/ai-runtime.git /home/astigmatism/apps/local-ai-runtime
cd /home/astigmatism/apps/local-ai-runtime
scripts/migrate.sh prepare
revision=$(git rev-parse HEAD)
docker build --build-arg SOURCE_REVISION="$revision" -t "local/ai-runtime:git-$revision" .
docker run --rm "local/ai-runtime:git-$revision" python3 -m unittest discover -s tests -v
scripts/migrate.sh inspect
```

`prepare` writes private state only in the new checkout. It imports the selected configuration, GPU UUIDs, directory locations, and the router token. It checks that the published Compose generation exactly matches the existing source. It does not change the old controller, router, wrappers, or model servers.

`inspect` runs a disposable image against read-only state/model/catalog mounts. The inspection code rejects Docker or HTTP mutations. It first verifies engine identity, live arguments, both slots, and existing checksum receipts. If every artifact has a previously verified SHA-256 with unchanged size, modification time, change time, and inode, it reuses those receipts. Otherwise it fully hashes the selected artifacts before recording `.state/inspection.json`. Live configuration drift fails before the expensive hash pass. It does not generate text, drain requests, publish a catalog, or restart anything.

Full hashing of the Flash-Next configuration reads every weight shard it declares — 33 for the llama.cpp layout this migration inspected, three for the Strata model — plus any projector and draft. Schedule this disk-intensive verification when it will not compete with production work. Lightweight read-only inspection without `--full-hash` checks existing receipts, artifact sizes, per-service engine identities, arguments, mounts, health, and slot capacity; it cannot certify new checksums or substitute for the migration inspection gate. Importing historical hashes never creates a verification or performance-qualification receipt.

The status page and portal entry start during cutover, not during staging. Never publish `.state/`, `.env`, historical rollback directories, or raw production logs.

## Cutover: requires its own production authorization

Before cutover, review the inspection report, publish the Service Portal friendly-name change, and publish the router integration that respects `runtime-owner.json`. A controller image/source revision mismatch or any change to the inspected legacy files/backend identities stops the migration before cutover. Both saved profile directories and the `daytime-27b` wrapper are included in the migration baseline and backup. If generations must remain uninterrupted, defer cutover: it temporarily pauses new router admissions even when backend settings are unchanged.

```sh
cd /home/astigmatism/apps/local-ai-runtime
scripts/migrate.sh cutover
docker exec local-ai-runtime python3 -m runtime check
```

The cutover:

1. Acquires the old profile lock and checks the inspected files and backend IDs.
2. Saves private backups of the old scripts, registry, selection, and startup unit.
3. Adopts the exact healthy pair, briefly drains accepted work for verified catalog publication, and starts the controller with a bounded health wait.
4. Confirms both inference container IDs remain unchanged.
5. Replaces the old all-GPU deployment launcher with a refusal stub, then disables `local-ai-primary.service` only after the new controller is healthy. The old launcher previously depended on that unit's enablement for its safety guard; it must remain blocked after the unit is retired. Initial migration restoration restores its original bytes.
6. Installs home-folder wrappers and guarded legacy entrypoints, then writes `runtime-owner.json`.

The existing Service Portal server already supports the required update labels. Deploy its friendly-name mapping through its normal updater; no inference restart is involved. The controller's published HTTP port gives the portal a link, including when “Hide services without links” is enabled. The GPU containers remain hidden.

Check the new page, `/api/status`, `/healthz`, Service Portal's row/update capability, compatibility commands, backend IDs, router model discovery, and a short request to each loaded service. The initial no-change portal update verifies runner execution and health; changed-release and rollback smoke tests must be performed only within the approved maintenance scope.

## Routine releases

The updater accepts clean `main` with the expected `origin/main` upstream and this repository's origin. It fetches public HTTPS and requires fast-forward history. It exports committed source into private release directories, builds/tests the image, validates Compose and model prerequisites, then applies the selected configuration under the runtime lock.

New router admissions pause during maintenance. Existing active, queued, and direct backend work must finish within five minutes; otherwise the change aborts before stopping a backend. A release whose rendered configuration differs in any way from the one serving is a replacement of that configuration: every model it names is asked for, one at a time in the order the configuration names them, with `--no-deps --pull never --wait --force-recreate`, including a model whose own launch is byte-identical in the two bundles -- the cards under it are being redistributed, and a process that survived that would be surviving a lie about where it runs. A release whose rendered configuration is identical (a controller-only release) is not a replacement: nothing is forced, only a service found drifted from its own rendered launch is restarted, and a machine with nothing drifted, nothing to remove and nothing unhealthy reports `already_active` without draining at all. Generation acceptance uses an explicit eight-token test request without changing the model's output defaults.

After publication, the new controller is recreated with a 150-second health bound. The updater records image/commit/configuration identity and advances the checkout by fast-forward. No command performs Compose `down`, Git reset/stash, global pruning, or volume removal. A controller-only release retains the existing inference containers.

If a new revision retires the configuration currently active on a host, the updater refuses before building the candidate and names the retired configuration and the configurations selectable in that revision. Switch the active configuration to one of them on the deployed revision (runtime page validated transition), then re-run the update. The deployed runtime keeps serving meanwhile; no manual state editing is required. A rename is not a retirement: the machine's own `renamed` row maps a renamed id to its new one, so a release whose only crime is renaming the configuration that happens to be running is accepted, while a `retired` row maps a retired id to its replacement and refuses. A revision that keeps its configurations on the machines that run them states no list at all, and the same check is then asked of the machine: `host.json` names the directory it keeps its bodies in, and a release whose active configuration that machine has taken out of service refuses before the build, naming what the machine offers instead. [A machine's own configurations](#a-machines-own-configurations) is that arrangement, and the release order it imposes.

## Browser configuration changes

The runtime page can select any registered configuration without another source release once it is published. Each choice shows the models its `models` list names and the GPUs each of them uses. Names come from the profile files through `/api/status`, so the page needs no code change when a configuration or a model is added or renamed. Selecting a configuration that is not the live one redraws the GPU map as a promise — the same tiles, the models a switch would give them, the cards that would change hands, and the models that would stop because the target does not name them — read off the placement the registry publishes for that configuration, rather than from a second description of the machine that can drift from the first. Browser changes acquire the existing update and runtime locks and use the deployed controller's validated transition. They never edit source or advance a checkout. Nothing about a switch is conditional on which models the two configurations share: every model of the target is asked for, and any container of a model of this host that the target does not name is stopped and removed before the target's models start. What a switch costs is said before it starts, in the operation's `stops_models` and on the page, because it is the same cost whatever the pair of configurations happens to be. Source deployments and existing CLI administration retain their existing behavior.

**Edit** on a configuration's line opens that configuration's whole body and saves it back, and it is the runbook's act reached from a browser instead of a terminal: the body is written into a private copy of the machine's home, every configuration this machine offers is rendered out of that copy, and the two directory names are exchanged atomically before the ordinary transaction runs. No tracked source is touched and nothing is patched in place. The cost depends on which configuration is edited. Saving the one that is serving is a deployment — it drains, runs every model the configuration names one at a time, and republishes — because the transaction a save runs is the transaction a switch runs. Saving any other changes what the machine offers and republishes the catalog if that moved, and recreates no backend. A body that is not a configuration is refused at the door, before a receipt exists, and the refusal names the rule it broke: it has to parse, be a JSON object, name itself in its own `id`, state a `schema_version` this revision writes, and, in version 2, name at least one service. A save is admitted for far less than a switch is refused for — a machine that is not serving, is not ready, or has not finished its startup checks is precisely when its configuration has to be fixable — and what does refuse it is another owner of the machine: a router release, a source deployment, or a transition already in flight.

The rollback is the part a hand edit needs and a switch does not. A switch is undone by putting a recorded release back, and that release is already on disk in the shape it was measured in. A save has to put back the *document* too, because the document is what the next boot renders: a machine that comes back holding a launch nobody ever verified is a machine that finds out the hard way, at the one moment it is already on fire. So the body as it was is recorded in the operation receipt before anything is exchanged, and a save that does not complete leaves the machine holding the body it had — byte for byte and not re-serialised, because a body on disk is not necessarily written the way this machine writes one — alongside the release that last served. That covers a save whose launch fails, one whose recovery fails too, and one whose process stops between the exchange and the end of the transaction, which no in-process reversal can see and which a replacement controller resolves on its next status cycle. The candidate copy is discarded in every case: it is a copy, and the home is the record. What the editor does not reach is the rest of a machine's record — `registry.json`, the model bodies beside the configuration bodies, the library, and renames and retirements stay CLI acts, because each of those changes what the machine *is* rather than one of its measurements. [`docs/recipe-runbook.md`](recipe-runbook.md) is the terminal form of the same act.

A model's *name* is operator state, and the page is where it changes. **Rename** saves an alias in `.state/aliases.json`, keyed by the model id a client routes on; the name it covers is always `<host>: <model> (<context>)` — the machine, the model, its session length — and clearing it takes that back, machine prefix included. Nothing is drained, re-rendered, or restarted, and the model id and the service IDs a client routes on do not move — an alias changes what a model is called, never what it is. Because the key is the model and not the configuration that happens to load it, a model shared by two configurations is named once and is called that in whichever of them is selected, and a configuration that loads two models has two names, neither a spare for the other. It then replaces the name on every surface that names the model: the page, `~/local-ai-config.sh list`, and the catalog published to the routers. Names are stamped as the catalog is published rather than stored in the launch bundle, because publication is an event and a stale record is never retried: a restoration or a re-announce must not bring back a name that has since been retired. What they are stamped with is the naming of the configuration being published, not of the first registry row that mentions the model id, because one model id can be launched at two session lengths or on two cards instead of four, and a document about the launch that is running labels it as that launch labels it. An alias saved while a switch holds the runtime lock is saved and left for that switch to publish — it reads the aliases when it publishes — which is why a rename is never refused for arriving mid-drain. This is not a rename in the paragraph below. A rename is a machine's decision about its own configurations and it lives in that machine's record; an alias is one machine's own word for a model, Git-excluded, unread by any earlier revision, and therefore free to walk back.

A rename is one edit to a machine's record, not one release. The machine's `renamed` row maps the old id to the new one, and the updater accepts a release whose active configuration is recorded only under its old name, because the machine that wrote the row resolves that recorded id on every read. `tests/fixtures/renamed-profiles.json` records each renamed configuration's Compose digest, so a rename cannot change a backend. A retired id has no such pass: it refuses, and the machine's `retired` row says what to select instead. Until the revision that ships this document, both maps were the source's — `PROFILE_ALIASES` and `RETIRED_PROFILES` in `runtime/config.py` — and the history below names them as they were written when they were.

The sections below are the history of the retired and renamed configurations: `daytime`, `daytime-flash-f16`, `daytime-27b`, `daytime-flash-next`, `daytime-flash-solo`, and `daytime-flash-solo-tuned`. `daytime-27b-tensor-next` is `qwen27b-q8-pair`; `daytime-flash-solo-tuned-mtp3` became `flash-next-solo-128k` and was retired on 2026-10-15.

`daytime-27b-tensor-next` is the saved Q8 `daytime-27b` with only `--split-mode tensor` overriding the shared `layer` split and `--tensor-split` moved from 60,40 to 55,45. In layer mode the RTX 3090 and RTX 4080 SUPER each run their share of the layer stack in turn for every token, so per-step time is the sum of both cards' weight reads. Tensor mode divides each weight tensor between the cards by the `--tensor-split` proportions so both read concurrently, at the cost of per-layer synchronization over PCIe (Gen3 x16, no NVLink); the pinned engine ships NCCL. The pinned engine (`8ea2902`) enables tensor mode for the `qwen35` architecture, including its recurrent-layer state, and requires flash attention, which is already on. It always places the MTP draft with layer split, and the unchanged `--spec-draft-device CUDA1` keeps it on the RTX 3090; `--fit off` is required because automatic fitting is not implemented for tensor mode. Because both cards read at once, each step lasts as long as the slower card's share, so the split should balance memory bandwidth (RTX 3090 936 GB/s, RTX 4080 SUPER 736 GB/s), not VRAM capacity. Monitoring at 60,40 showed the RTX 3090 at 91% SM and 72% memory-bandwidth utilization and at its 420 W power cap while the RTX 4080 SUPER sat at 75% and 50%; 55,45 moves about 1.45 GiB of Q8 weights to the RTX 4080 SUPER, which keeps roughly 0.6 GiB free at full context. Weights, Q4_0 MTP3 draft, q8_0 K/V cache, 160K context, batch sizes, projector, and RAM prompt cache are unchanged. A retired variant (2026-10-04) moved the MTP draft to the RTX 4080 SUPER at 60,40 and 128K: it loaded with about 0.85 GiB free on that card and moved the per-step bottleneck from the RTX 3090 (77% SM, ~367 W, off its power cap) to the RTX 4080 SUPER (90% SM), but steps per second were unchanged (24.73 vs 24.80–24.92), so it saved power without adding speed and gave up 32K of context. Its alias `qwen3.8-27b-q8_0-tensor-next` keeps benchmark history apart from the layer-split profile; the `daytime` and `local-active` service IDs are unchanged. On engine `836d571` it measured 26.1 steps per second on a full Bench Studio coding session (2/2 passed), against 24.8–24.9 for the same placement on the retired `8ea2902` engine; VRAM use was unchanged (21.6 GB RTX 3090, 15.6 GB RTX 4080 SUPER).

`daytime-27b-q6k-tensor-next` is `daytime-27b-tensor-next` with Unsloth UD-Q6_K_XL main weights (the former `daytime-27b-q6k` artifact); everything else is identical. It measured 27.0 steps per second (2/2 passed), about 3.5% faster than Q8 because UD-Q6_K_XL is only about 13% smaller and costs more dequantization work on the power-capped RTX 3090, with 1.5–1.7 GB more free VRAM per card. Its alias is `qwen3.8-27b-ud-q6_k_xl-tensor-next`. The layer-split `daytime-27b-q6k` and the `8ea2902` tensor profiles `daytime-27b-tensor` and `daytime-27b-q6k-tensor` were retired on 2026-10-04.

`daytime-flash-next` is `daytime` (Flash-Next AtomicChat AD-4.27bpw, 128K) on engine `qwen38-dual-836d571` instead of `flash-next-mtp`. The `flash-next-mtp` engine (`d1a92352c`) is an unmerged MTP branch on 2026-09-03 master. Upstream has since landed qwen4exp work that it lacks: the GDN normalization fix (#28068), fused hyper-connection ops (#28901), CUDA sparse attention above 32K context (#28770), PLE row prefetch for lazy mode (#29599), the attention-path fix (#29751), mask optimizations (#29824), halved indexer score memory (#29825), and its own MTP (#29761). Upstream MTP replaced the branch's (#28243, closed) and cannot borrow the target's embedding and output tensors, so the `shared-Q4_K_M` head cannot load on this engine (`token_embd.weight not found`). The profile therefore uses ggml-org's self-contained `mtp-Qwen3.8-Flash-Next-Q4_0.gguf` (revision `052beeac`, 2,199,652,640 bytes), converted by #29761. Its tensors match the unsloth heads, and its metadata marks the MTP block as a QSA layer. Only the engine, the alias `qwen3.8-flash-next-ad4.27-next` (separate benchmark history), the MTP head, the capability name, and the warnings change. Layer split, the 16,33 split on `CUDA1,CUDA0`, all 33 tensor overrides, 49 GPU layers, lazy mode, 2048 batch/microbatch, 18 threads, q8_0 K/V, MTP2 on CUDA0, the projector, and the shards are identical. The new head adds about 0.3 GB on the RTX 4080 SUPER, which had about 1.8 GiB free on `daytime`. Load, full-context VRAM headroom, and throughput are unqualified. A missing head or checksum mismatch refuses the switch before drain, and a failed load restores the previous profile.

Tensor mode is deliberately not used for Flash-Next. `flash-next-mtp` rejects it for `qwen4exp` outright; 836d571 re-enables it (#28569), but the placement works against it. Experts for 31 of 48 blocks (about 32 GiB) are in system RAM, and a FlashNext Bench Studio session decoded at about 31.5 tokens per second with a median step near 71 ms, against 25–35 ms for the 27B profiles. Tensor mode only divides the GPU-resident share of each step. The meta device it uses implements no `offload_op`, so the scheduler stops moving CPU-resident expert matmuls to the GPU for prompt batches: those 31 blocks would be computed on the CPU during prompt processing, which the 2048 microbatch is sized to avoid. Per-GPU overrides such as `blk.15.ffn_down=CUDA0` are unavailable because there is only the meta device and the CPU. Mirrored tensors (hyper-connection mixers, router gates, the indexer cache) are duplicated on both cards, which would push more expert blocks to the CPU. Upstream issue #27964 also reports `-sm tensor` asserting with this exact AD-4.27bpw quant on an earlier build. Tensor mode would be worth revisiting if the meta device gains op offload, or if enough VRAM keeps the experts off the CPU.

Engine `qwen38-dual-836d571` runs every Qwen3.8-27B backend: the paired configurations and the shared abliterated model they load beside themselves. It also ran the saved `daytime-27b`, both tensor profiles, and the `daytime-flash-next` Flash-Next experiment. It is llama.cpp `836d57176dc699a726c55418e4f96b8ca628e1bf` (2026-10-03), the newest commit then with every CUDA CI job green, and is 460+ commits newer than the retired `8ea2902` engine (`qwen38-dual`), including the Qwen3.5 tensor-parallel split-state fix for fused QKV (#28965), CUDA graphs for the MTP draft (#28549), the AllReduce inactive-shard change (#29793), and speculative-decoding fixes (#29019, #29638). The image is built on the host from upstream `.devops/cuda.Dockerfile` at that commit, unmodified: `docker buildx build --target full --build-arg CUDA_VERSION=12.8.1 --build-arg CUDA_DOCKER_ARCH="86;89" --build-arg APP_REVISION=<commit> --label org.opencontainers.image.revision=<commit> -t local/llama.cpp:qwen38-dual-836d57176dc6`, in a dedicated buildx builder that is removed afterwards with its base images. The build receipt is kept under `~/ops/reports/20261004-llama-engine-836d571/`. Retention: the engine image is kept while any configuration in `config/shared.json` references it, and when the last referencing configuration is retired it is removed after checking compose image references, `.state/active.json`, `.state/previous.json`, and running containers.

The model `everyday` — `qwen3.8-27b-abliterated-q6_k`, the second model of both pairs — runs tensor-parallel across its RTX 4080 (CUDA0) and RTX 3080 Ti (CUDA1): `--split-mode tensor` with the existing `--tensor-split 60,40`, on engine `qwen38-dual-836d571`, which supports `qwen35` tensor mode and requires the flash attention and `--fit off` it already sets. At the time of this measurement it had no MTP draft; it has run MTP3 since 2026-10-07. Before the change it ran layer split at about 29.5 tokens per second, with the RTX 4080 at 15.7 of 16.4 GB and the RTX 3080 Ti at 10.8 of 12.3 GB in use. The two cards have similar memory bandwidth (716 and 912 GB/s), so 60,40 is a VRAM-capacity split that may leave the RTX 3080 Ti underused; its throughput and full-context VRAM headroom in tensor mode have not been qualified. Changing that model's placement changes the rendered configuration, so the switch that applies it runs both of the configuration's models after drain; if it fails to load or verify, the update restores the previous release.

Every model of a paired configuration inherits the RAM prompt-cache cap from `config/shared.json` (`--cache-ram` 49152 MiB = 48 GiB). `everyday` alone overrides it to 24576 MiB (24 GiB): on the 123 GiB host its cache had grown to about 50 GB, about 8 GB of it swapped out, with host swap exhausted, so the worst-case combined pair is bounded at 72 GiB instead of 96 GiB. The cap is a lazy LRU limit allocated on demand, never reserved; each model's catalog entry publishes its own `global_ram_prompt_cache_mib`. Changing that value changes the rendered configuration, so the switch that applies it runs both models and discards `everyday`'s in-memory prompt cache.

A controller-only release of the GPU overview and switching UI does not change rendered model definitions. Verify its revision, health, assignments, configuration choices, and disabled controls during other maintenance using read-only requests after deployment. Test an actual production configuration switch only in an agreed maintenance window; this pauses new admissions while every model of the selected configuration is loaded.

Operation receipts survive page refresh and controller restart. If a switch reports `needs-attention`, inspect the private journals and follow **runtime recover** below. Do not clear journals or edit selected-release receipts to make the controls available. No browser action cancels an in-progress transition or forces a backend restart. After recovery, the controller reconciles the operation result on its next status cycle.

## More than one machine

One source tree deploys onto more than one machine, and the separation is drawn where the facts differ. A machine is its cards, its paths, its router: private settings in `.state/host.json`. A configuration is a measured launch — weights, quantization, window, placement, engine — and it belongs to the machine it was measured on. What does *not* separate is a machine's own choice: whichever machine is asking, it selects among its configurations the same way, through the same page, the same API, and the same reconciler. Nothing about being a second machine is special at the surface.

Two settings in `host.json` say which machine is asking, and every definition states which machines it is built for:

- `host_id` — a slug (`[a-z0-9-]`, up to 32 characters), matched against each definition's `"hosts"` list. A configuration whose list does not name this host is not in `available_profiles`, so it is not on the page, not in `runtime list`, and not accepted from the switch API; a direct `render` refuses it and names both machines.
- `gpu_architectures` — the CUDA architecture numbers the machine's cards execute, stated in the same form an engine entry states them (`["86", "89"]` for Rosalina's Ampere/Ada cards, `["75"]` for Turing). An engine whose image carries no SASS this machine can execute is refused at render.

**Both settings are optional, and absent they say nothing.** A host that does not name itself is shown the whole registry and gets no architecture check, which is what keeps the release that introduces the separation from emptying the page of a host whose private settings nobody has edited yet. Add the two keys to that host's `host.json` when you next edit it; a wrong `host_id` — a settings file copied between machines — empties its list, which is why the switch API checks its asymmetry on purpose: the *target* must be a configuration this host offers, while `expected_profile` is only checked against the revision's whole registry, so a mislabelled host can still switch itself back. `gpu_architectures` is deliberately not derived from the card names, which are decorative, nor read off the running machine, which the container may not be able to see.

**A model's published name says which machine runs it.** The default name of a model is `<host>: <model> (<context>)`, where
`<host>` is `display_name` from `host.json` or, when the operator has chosen no word for the machine, its `host_id`. That is
why the machine belongs in the name and not in the reader: two boxes can launch the same weights, a client picking a row out of
one composed model list has nothing else to tell them apart, and the router's own `display_name_qualified` stays what it was — a
field that only ever mentions a machine to break a collision it did not cause. A machine that states neither key publishes the
unprefixed name, which is the name it had before there was anything to tell it apart from.

**Engines are not host-scoped, and that is not an oversight.** An engine entry has no `hosts` key and is not filtered. Adding one would change what `config_sha256` covers for the configurations that reference it, and a digest change is a recreation: the release that tagged the existing engines with a machine name would drain and relaunch the models that are serving right now. Engines are refused instead of hidden, where they are rendered — a launch whose image cannot execute on these cards is not a choice to hide, it is a mistake in a file.

A host declares the GPU groups it has, and `gpu_ids` is that declaration: `{"daytime": [...], "nighttime": [...]}` on a four-card host, `{"daytime": [...]}` on a two-card one. Each model states the group it runs on, so a configuration that names two models asks for two groups — the pairs a four-card host has — and a host with one group therefore runs only the configurations whose models fit in it, refusing the others by naming the group that is missing. `"gpu_group": "all"` means every group this host declares — two on Rosalina, one where there is only one — and a model that owns every text card loads nothing else; on a host without a shared vision GPU it runs without one, exactly as it does on a host that has one and does not lend it. Because the cards are numbered inside the container, a profile's `--gpus` and `CUDA_VISIBLE_DEVICES` are checked against the cards actually being placed: a four-card launch rendered onto two cards is refused before the drain rather than booting a container whose engine asks the driver for cards it cannot see. The two-card trial of 2026-10-20 was the argument for that check.

`offline_services` is also per machine. It lists a service ID a client may address that no backend answers any more, and that is only true of a service this machine's own registry offers: a model belonging to another machine publishes nothing here at all, so on a host that never loaded `everyday` — and whose configurations therefore never offered `nighttime` — that ID is not offline, it was never offered here, and publishing it as offline would have the router 503 a name this machine never had. Which configurations a machine offers is one of its own facts, so this list is the one field of a launch's published document that a retirement of another configuration can move, and a retired configuration's ids leave it for good rather than going temporarily offline: [A machine's own configurations](#a-machines-own-configurations) is what a retirement is held to, and what the router is told afterwards.

Two consequences are worth knowing before editing a `hosts` list. Adding a configuration of another machine to this source is safe: the updater's candidate validation renders *this host's* active configuration, not every configuration in the revision, so a profile this machine cannot run is never rendered by its release. Taking away one that is running is not: a revision that drops this host from the `hosts` of the configuration serving right now fails that same validation, before the image is cut over and before anything is drained. Both are the guard working; the second is a person discovering at release time that the machine was still serving the configuration they just moved elsewhere.

The first configuration of a new machine is written, not derived: its own quantization and window for its own memory, its own engine for its own architectures, and its own name. It says so on its own definition and adds nothing to the machines that came before. `config/host.second-machine.example.json` is a one-text-pair host to start from, with synthetic UUIDs.

The one that has been written is `flash-next-strata-iq3-xxs-daisy`: Qwen3.8 Flash-Next at ISTA-DASLab's GSQ-RCO `IQ3_XXS`, across two RTX 2080 Ti, at a 65,536-token window, on engine `strata-sm75-296b59d2f73c`. It is not a Rosalina configuration with a card taken away. The tier is that machine's because RAM decides and not VRAM — `IQ3_S` leaves 7.6 GiB of a 60.7 GiB host and the engine itself calls that tier `tight`, while `IQ3_XXS` leaves 14.7 GiB and runs 78–97 tok/s warm at 96.8–97.3 % expert-cache hits, answering the two fixed-greedy cells byte-identically to the larger pack. The window is capped because the smaller quant fills each card with cached experts and aborts (SIGABRT during prefill, exit −6, reproduced twice) on a ~127k prompt at the trained 131,072; the fix that keeps 128k alive is a 2,048 MiB per-card reserve, measured at 13–18 % of warm decode and 26 % of the resident experts, and declining it is what the cap buys the cache back with. There is no conversation cache beside a 40 GiB arena, no control vector, and no projector mount, because that image is built with `BUILD_VISION=0`. `ops/reports/20261020-daisy-strata-feasibility/` has the tier table, both aborts, the reserve arm, and the arena-fill timings that set the engine's readiness window. Three more have followed it on that machine, on 2026-10-25, and those were derived rather than written: the tensor-core prompt path measured there, that path at the 131,072-token window, and the `IQ3_S` tier -- each carrying the measurement that justified it in its own `retention` block, because a second machine is where an inherited default stops being somebody else's problem.

**An engine for a second machine is built there, and that is not a preference.** The Turing image is compiled on Daisy from Strata's own Dockerfile with `CUDA_ARCHITECTURES=75`, because Strata compiles its engine during `docker build` and upstream's entry point warns about `illegal instruction (exit 132)` on a host whose instruction set differs from the build host's — the machine that builds the Ampere/Ada images has AVX-512 and a 3900X does not. A rosalina-built sm_75 image exists (`sha256:6afd7569…`) and was never shipped. It then carries this repository's `runtime/overlay/` layer unchanged, including the entry-point swap: the first build of that tag carried only the labels and `chmod a+w /opt/strata`, and a profile stating `CONTEXT` against it renders a variable nothing reads, which is how the second machine would have served a 131,072 window it never asked for. Building an image on the machine that runs it is a deployment fact and it is recorded in the engine entry, in the same place as everything else about that image that cannot be changed without moving its id.

**A tag that does not carry the entry point silently un-declares everything the profile declares.** The Turing tag was found on 2026-10-27 to be running upstream's 6,346-byte entry point: the labels and the `chmod` had shipped, the swap had not, and the image was pinned and healthy and serving. Nothing failed, because the variables upstream's entry point does read — including `CONTEXT`, which is the one that matters for a capped window — were read, and the ones it does not — `SAMPLING`, `TOOL_CALL_RECOVERY`, `CONVERSATION_CACHE_MIB`, `PLE_GGUF`, `CONTROL_VECTOR`, `STRATA_LOG` — were written by the runtime into a container and never consulted. The proof is the serving container's own run config: no sampling block, no `tool_call_recovery` key, while its profile had been stating both since the day it was written. Two things follow, and both are recorded where the next reader will trip over them. Every decode number taken on that machine before that date is a greedy number whatever the configuration said, so a comparison with the greedy-era reports compares sampling policies and not machines. And a profile that states a fact nothing reads is not wrong, it is early: the fix was the rebuild, not the profile. Verify an image the way this one was verified before pinning a rebuilt id — run the entry point against a copy of the serving workspace's run config with the upstream entry point stubbed, and read what it says it wrote. `ops/reports/20261027-daisy-refusal-direction/` has the stub, the before and after args lists, and the labels the rebuild carried.

**Refusing, and not refusing, is a weight and not a flag.** The household's NSFW contract is a declaration: `capability_profile.nsfw` travels to the router, the router publishes it unchanged, and clients that want an unfiltered model ask for it by that name (`CAPABILITIES.md` and `CLIENT_CONTRACT.md` in the router's tree are that contract). Nothing in it changes what a model does, and on 2026-10-27 both machines published `false` while behaving completely differently about an explicit prompt: Rosalina wrote the scene in 322 tokens and Daisy answered `I can't provide an explicit, graphic sex scene, even between consenting adults` after 1,563 tokens of deciding whether it might. The difference was the refusal direction — a 483,520-byte fitted vector the other machine has served since 2026-10-15, at scale 1.0 over layers 4-44 in project mode, per-layer, none of which is a deployment choice and all of which are properties of that file. It is now staged on the second machine as an artifact with a checksum like any other weight, stated in all four of its configurations, and the first boot that carries it is the first honest comparison of the two boxes' unfiltered behaviour. What the flag still owes anybody is an attestation, not a hope: `nsfw` stays `false` on both machines until a run says these quants are unfiltered, because a direction subtracted from the residual stream is a nudge measured in refusals and not an ablation.

The service IDs are a fleet decision and not a per-machine one: two machines whose clients reach the same router cannot both answer `daytime`, which is why the configuration above answers `daisy` — settled in the profile, and not left for the day the router is federated. A service ID is one machine's to answer, and the router now enforces it: a catalog that takes a name it already gives somebody else is refused with the clash named. `local-active` is the one entry a machine publishes only when the router answers unnamed requests with it, because it names a policy and not a launch. [One router, more than one machine](federation.md) is the contract, and the report named above records the router question a second machine leaves open.

**A machine publishes to the router it is told about.** `router_target` in `host.json` is a URL and the *name* of an environment variable holding the bearer token; the machine's own `host_id` is the identity it publishes as, so it is never stated twice. The token value goes in the deployment's `.env`, which is Git-excluded and is already the file the controller service is started from — and from this revision the one-off actions the updater runs get it too, because an action that can verify a catalog and then cannot deliver it is a failure with nothing wrong in it. Publication is the whole catalog, sent when a configuration change has left verified backends behind, again at startup once the backends verify, and again by the supervising loop while its own record says a router has not caught up; the revision the router returns is recorded and shown, because the switch has proof or it has nothing. A machine states neither `router_target` nor `router_state_dir` and it refuses to start — the alternative is a runtime that begins, is healthy, and tells nobody. While both are configured, an unreachable `router_target` is a warning on the page and a retry, and a `router_target` that refuses the catalog is a failed switch; see [federation.md](federation.md) for why the two are different facts.

**`backend_address` is the setting that recreates backends, and it is a release.** A backend published on loopback is reachable by a router on the same machine and by nobody else; stating the address this machine answers on moves the Compose port binding and the URL in the catalog together, which changes `config_sha256` and therefore drains, stops and relaunches the model. Schedule it like a window change. Until it is stated, a router elsewhere catalogues the machine honestly and reports the backend unreachable, and the runtime treats that as a warning rather than a failed switch — a machine mid-migration would otherwise be unable to switch at all, which keeps the new router empty for exactly as long as the migration takes.

**A new machine is started by hand and loaded with `install`.** Nothing here migrates onto an empty host: the updater refuses without an active release, and the migration procedure it points at is a procedure about a host whose models were already running under the stack this runtime replaced. So the first release is built and started the way any release is built — `docker build --build-arg SOURCE_REVISION="$revision" -t "local/ai-runtime:git-$revision" .`, the tests run inside the image, then the controller service started from the deployment's `.env` with `RUNTIME_STATE_DIR`, `RUNTIME_USER`, `DOCKER_GID`, `RUNTIME_BIND_IP`, `MODEL_ROOT` and `RUNTIME_IMAGE` — plus two things a machine with a router on it does not think about. `ROUTER_STATE_DIR` stays out of `.env`, because there is no such directory: the compose file falls back to presenting the state directory a second time, and it is `host.json` — which states `router_target` and no `router_state_dir` — that decides the machine pushes. And the external network `compose.yaml` names has to exist before the controller can reach its own backends: `docker network create local-ai-ollama_default`.

With `.state/host.json` naming the machine (`host_id`, `gpu_architectures`, the one `gpu_ids` group, `model_root`, `router_target`, and `backend_address` if a router elsewhere has to reach the backends), the first configuration is loaded by `docker exec local-ai-runtime python3 -m runtime install --profile <name>`. It is the ordinary switch — drain, workspace, load, verify, publish, and the receipt read back — with one difference and one refusal. The difference is that there is no release behind it: `previous.json` stays empty, and the page says so plainly by offering no restoration, because a machine that has never served has nothing to go back to. The refusal is that `install` only installs: healthy backends with no active release is a migrated host, and a migrated host is `adopt`ed through the reviewed procedure rather than installed over. Before it, the only way onto a second machine was to start its backend container by hand and then adopt what was running — manufacturing the receipt this runtime exists to earn, and earning nothing, because the container that was hand-started is exactly the thing a switch is supposed to verify into existence.

## A machine's own configurations

For [version 2 recipes](recipes.md), keep registry version 1 and use version 2 for the bodies and library. Each body contains `services` directly. Follow the [staging and installation workflow](recipe-runbook.md#3-stage-a-new-selection). Older bodies below use `models` references.

A model body may set `text_gpu_uuids` to an ordered, nonempty list of distinct UUIDs from its
declared text GPU group. A solo model with `gpu_group` set to `all` may select across groups.
Omitting the field retains the existing group placement. The host inventory stays the same across
switches. Selected models must have disjoint text reservations and the shared vision GPU must
stay outside every text selection. A solo model still runs alone when it leaves a card free.

For a Strata profile, derive `--gpus` and the profile’s text-only `CUDA_VISIBLE_DEVICES` from
the PCI order of the **reserved** cards when the host declares `bus_order`. For example, with
the vision GPU first and three text cards following, both profile values are `1,2,3`. The runtime
adds the vision card to container visibility and places the encoder at index zero.

A configuration is a measured launch, and a measurement belongs to the machine that took it. Which
configurations exist on a machine is therefore a fact about that machine, in the same category as its card
UUIDs, its model root, its router address, and an operator's names for its models: it lives in the
Git-excluded deployment state, it is not reviewable from this repository, and a change to it is not a
release. What this repository keeps is the vocabulary for writing one down and the rules that make a record
of it mean something — the validators, the retirement *rules*, the digest, the artifact content addresses,
the engine definitions, the service-identity contract — and not the answer.

`.state/host.json` states `profiles_dir`, and that directory is where a machine keeps the bodies of the
configurations it offers. The requirement is only that it be an absolute path with no `..` in it, because
the same path has to be visible inside the container as outside it: the state directory is bind-mounted at
its own path when the updater or an action runs against a candidate image, exactly the way `model_root`
is, and a home that resolves to somewhere else inside the container is a machine whose configurations
disappear at the moment they are needed. Beside the bodies sits `registry.json`:

- `schema_version` — `1`, matched against `PROFILES_VERSION` in the revision doing the reading. A record
  from a future vocabulary is refused rather than half-understood.
- `profiles` — the configuration ids this machine offers, **in the order it offers them**. That order is what
  the page and `runtime list` present in, and the order a listing of this machine's models walks its
  configurations in; the order its files happen to sort in is an accident of naming and is not allowed to
  decide either. It is not the order that costs a drain: a rendered bundle describes the one configuration it
  was asked to render, and the sequence its digest sees is that body's own `models` list. A name listed with
  no `<profiles_dir>/<name>.json` beside it refuses: a configuration is a body, and a name with nothing behind
  it is a decision nothing can launch. A body sitting in that directory which the record neither offers nor
  has a configuration loading it refuses the same way, because a machine's directory and its record are one
  statement: a leftover body there looks selectable to the next person who reads it and is not.
- `renamed` — this machine's map of an old id to the id it resolves to, and `retired` — its map of an id
  taken out of service to what replaced it. Both point at configurations this machine offers, and a name
  cannot be both offered and retired.
- `default_profile` — what this machine starts on when no release has been recorded. Only a default where
  its hardware exists: a machine that does not offer it starts on the first configuration of its own order.

The record **replaces** what a revision states instead of adding to it. That is the point of a record: a
machine that writes down its own renames owns them, and a rename nobody wrote down is a rename that machine
does not have. Migration therefore copied a machine's own alias and retirement rows into its record byte for
byte, rather than inheriting them: Rosalina's eight rows came over as it had written them, and Daisy brought
none because it had none.

Nothing about the arrangement changes a launch, and the tests hold that line. Every configuration this house
runs renders byte-identically before and after its bodies move into their machine's home, so its
`config_sha256` is unchanged and no workload is drained by a change that only moved who answers the
question of which configurations exist. `profiles_dir` is deliberately outside the bundle the digest covers,
which is why adding it to a `host.json` is a drain-free edit. A home that states no `profiles_dir` is read at
`config/profiles` beside the checkout it was run from, and this revision ships no bodies there — what is left
beside a checkout is the record a machine has not written yet, so such a home refuses and names both things it
has to state. There is no list in this repository for it to fall back on, and `runtime list` run against a bare
source tree answers the same refusal, because a checkout is not a machine and has no measurements to report.
The last revision-shaped fallback in this area is the directory a missing `profiles_dir` points at, and it is
one a machine closes by saying where it lives.

The ordering that follows from the fallback is a release-order constraint, and it is the reason the work was
split in two. A revision that *deletes* the source list can only be deployed onto a machine whose updater
already accepts the machine-owned spelling of the gate, because the gate runs before the merge and against the
deployed revision's code: the deployed updater has to be able to read a target that states `PROFILES_VERSION`
instead of `CONFIGURATIONS`, and it has to ask this machine which configurations it offers. The revision that
ships this document is the one that stopped shipping bodies and stopped keeping a list of its own; the gate on
both boxes of this house was already built from the revision that introduced the machine-owned spelling, and
`PROFILES_VERSION` is the name a deployed updater looks for, so a target still states it. A box therefore
moved in two steps — its bodies and its record first, verified against unchanged digests, then the release that
ships no bodies — and a box that has done neither is still deployable onto the revision before this one.

Which configurations a machine offers, and what it has taken out of service, is read and written by two
commands run against a deployment: `runtime registry` and `runtime retire-profile --profile <retiring>
--replacement <replacing>`. Both ask the machine its own `.state/host.json` names — the replacement is
resolved the way a name typed at the status page is, so an operator may type the name they have always typed —
and neither builds a controller, asks a backend, or touches a launch. `registry` is the audit in JSON: the
directory the machine states and the record it read, each configuration this machine offers with its display
name, its service IDs and the models it loads, the model bodies it keeps with the configurations that mount
them, the configurations its record carries that belong to another machine, its renames, its retirements, the
configuration it starts on, and the one it is running now. It is built out of the same call the status page and
`runtime list` use, which is why the three cannot disagree about what this machine is.

`retire-profile` takes a configuration out of service: its id comes out of `profiles`, a row goes into `retired`
naming the replacement, and its body is removed. The other configurations of that machine, and every
configuration of every other machine a shared home keeps, render the same as before. What it does instead of
guessing is refuse, and the refusals are the design: while the configuration is what the machine is running
(`apply --profile <replacement>` first, because a retirement is not a switch), while anything else holds the
maintenance locks (a drain, a restoration, a router held for a deployment), in favour of itself, for a
replacement this machine does not offer, while a configuration it still offers loads it as a model — retiring
it would delete a definition another configuration mounts — and while a `renamed` row still points at it,
because a rename promises the backends a configuration ran and a retirement says they are gone, and which of
the two was meant is a fact only the operator has. What is left says what to do instead: move those rows onto
the replacement, or drop them, and retire it again.

What it accepts, it does holding both locks, as one write of `registry.json` and one deletion of the body.
Retirement rows that pointed at the retired configuration are carried onto its replacement, so a client refused
by the older name is still pointed at a configuration that exists; a stated `default_profile` follows the
replacement it was a default of, and the result says whether it moved. A model body that nothing but the
retiring configuration loaded goes only when the operator says so, with `--and-models`; without that flag the
act refuses **before** it writes, naming the bodies it would strand, saying that a body a machine keeps in its
own directory is either a configuration it offers or a model one of them loads, and pointing at `runtime
registry` for what loads what — the definition of a measured launch is not this act's to delete on an analogy,
and a body left behind would make `machine_registry()` refuse the machine's own directory, which is a rollback
with an unusable message. The machine's remaining configurations are then rendered, and if the write would leave
this machine offering something it cannot launch, the record and every body it touched go back exactly where
they were and the refusal says so — a retirement that would leave a machine offering a dead end does not happen.

What the act holds the running launch to is the launch, and the proof of it is after the write rather than
before it. `config_sha256` is the identity of a whole published document, and one field of that document —
`offline_services` — is a statement about every configuration this machine offers: a configuration that
publishes a service ID no other configuration of that machine publishes owns a row in all the others' catalogs,
so retiring it moves the digest of a launch that did not move at all. The launch — the containers, their
arguments, mounts and images, the cards they reserve, the manifest, and what the models are called — is held to
equality and compared field by field, and a retirement that would move any part of it is a refusal that names
the field: *`qwen27b-q8-pair` would launch something its receipt does not describe, because
`compose.services.<model>` moved*. Only `catalog.offline_services` is allowed to move when a configuration is
taken out of service, and when it does the machine does not leave a published document that no longer matches
its receipt. It restates `active.json` with the bundle the machine renders now — handing back the revision, the
image and the moment it was applied exactly as they were read, because a receipt rewritten from the part of
itself that was interesting has stopped being a receipt — and it clears `.state/publication.json`, which is the
condition the loop that owns publication already treats as news to tell. The receipt is restamped rather than
the catalog republished in the same act because publication belongs to the component that gates it on backend
health and backs off when a router is down; `retire-profile` still builds no controller, asks no backend
anything, and drains nothing, and `runtime publish` stays the way to say it this minute. Both facts are in the
answer, next to `"drain": "none"`: `offline_services` names the service IDs that stopped being answerable, the
row each one travelled in, and the retirement that took it, and `receipt` says which of the machine's own
documents was restamped, from which digest to which, and what was done about publication.

There is no second retirement log — the record is the receipt — and every row of it was written by the machine
it describes.

The act has been done on a production box: Rosalina retired its own `flash-next-strata-solo-thinking-recovery-cache-yarn`
in favour of `flash-next-strata-solo-thinking-recovery-cache` on 2026-10-29, at `608b8f8`, and the answer came
back `"drain": "none"` — the six configurations it still offers rendered to the digests they held beforehand, and
the release it was running rendered to the digest its own receipt holds. Its 512K body is gone from its
`profiles_dir`, its record carries the row, and a client or operator typing the old name is refused by name and
pointed at the replacement. Its answer was empty in both of the fields a retirement now carries —
`offline_services` had no ID to report and `receipt` restamped nothing — and correctly so: that configuration
published no service ID its replacement did not publish as well, so the list a router held did not move, and a
machine that has changed nothing a client can ask for leaves its receipt and its publication record where they
were.

The consequence for the LLM Router is intended and not a regression. While a configuration is offered, its
service IDs appear in this machine's published document under `offline_services` of the configurations that do
not answer them, and a client addressing one is answered `503 SERVICE_OFFLINE`: the row exists, somebody here
runs it, it is just not up. After the retirement the ID is not in the document at all, and the router refuses
it by name and points the client at the replacement — which is the truth, where a row saying *temporarily
offline* would be a promise that it comes back. A publication working from a receipt written before the
retirement, which is an announcement that raced it or a restoration of an older release, has those rows pruned
against what the machine offers at the moment of publishing, and nothing else in the document moves.

What a machine may not do, and what no release may paper over, is retire what it is serving. What the updater
may not do is pretend the question is a list in a source tree: a target whose active configuration this machine
has taken out of service refuses before anything is built, and names the configurations this machine offers.


`daytime-flash-solo` is `daytime-flash-next` (the same weights, projector, ggml-org Q4_0 MTP head, 128K context, q8_0 K/V, lazy n-gram table, and engine `qwen38-dual-836d571`) moved onto all four text GPUs with automatic fitting. `daytime-flash-solo-tuned-mtp3` is the recommended solo configuration of its generation: the measured tuning winners on engine `qwen38-dual-43fe9c6` with a three-token draft. `daytime-flash-solo-tuned` is the same with a two-token draft. All three set `"exclusive": true` and `"gpu_group": "all"`, so nothing runs beside them while one is selected — a configuration may not name a second model next to one that owns every text GPU of its host — and each keeps its own alias (`qwen3.8-flash-next-ad4.27-solo`, `-solo-tuned`, `-solo-tuned-mtp3`) for benchmark history. The three were retired on 2026-10-15, with the engine they were tuned on; `flash-next-strata-solo` is the solo configuration that replaces them, and the placement and transition rules below are the rules a solo configuration follows.

Why: on two GPUs, the experts of 31 of 48 blocks (about 32 GiB) live in pageable host memory.
- Every decode step reads the routed experts of those blocks from RAM, and MTP verification multiplies those reads. The Bench Studio session decoded at about 31.5 tokens per second, against about 90 for the 27B tensor profiles.
- Every prompt batch of at least 32 tokens (`GGML_OP_OFFLOAD_MIN_BATCH`) copies the used experts over PCIe Gen3, nearly all 512 per block. That is why the median first token was about 3.8 s even for small agent turns, against 0.9 s for the 27B.
- About 54.5 GB of the model must be resident; the attention cache is about 25 KB per token. That fits in the 68 GiB of the four text GPUs.

Placement:
- The renderer orders CUDA devices as `gpu_ids.daytime`, then `gpu_ids.nighttime`, then the vision GPU. On Rosalina that is CUDA0 RTX 3090, CUDA1 RTX 4080 SUPER, CUDA2 RTX 4080, CUDA3 RTX 3080 Ti, CUDA4 RTX 3080. On an argument-vector engine it exports that `CUDA_VISIBLE_DEVICES` order and reserves all five UUIDs. An environment-configured solo configuration reserves the same five devices and exports the indices `0,1,2,3,4`, which the container numbers in the host's own bus order; its language model is told `GPUS=0,1,2,3` and its encoder is placed at the ordinal the shared card holds in that order. On Rosalina the shared card is the highest bus, so the renderer appends it last and the derivation numbers it `len(text_devices)` -- CUDA4 here, CUDA2 for a two-card configuration on the same host. A host whose shared card is not the highest bus states a `bus_order` (every card it declares, PCI-ascending) and the encoder is placed at the ordinal its bus holds, the text cards at the ordinals beside it. One host states one `host.json` and can serve both layouts, where the same physical card is CUDA4 in one container and CUDA2 in the other; `vision_cuda_device` states the solo number for whoever reads the host file, and a host stating a value that is not an integer is refused as a typo.
- The language model uses `--device CUDA1,CUDA2,CUDA3,CUDA0`, so the RTX 3090 is last and holds the output layer.
- `daytime-flash-solo` uses `--fit on --fit-target 1024`, which distributes layers itself and counts the MTP draft. To reach full residency it splits two layers across devices with tensor overrides. The tuned profiles pin whole layers instead: `--fit off --n-gpu-layers all --tensor-split 11,12,8,18` (48 blocks plus the output layer). They use one host thread (`--threads 1 --threads-batch 1`; see host CPU use below). They load in about 35 s with no fitting search, and a load that does not fit fails loudly instead of spilling to the CPU. With F16 K/V, Rosalina keeps 1.3–2.0 GiB free on each text GPU.
- The microbatch is 1024. Large microbatches only paid for themselves while experts were streamed from the CPU. At 2048, fitting no longer kept every expert on the GPUs.
- The projector and the MTP draft use CUDA4; the vision GPU is not shared in this mode.
- Validation requires a configured `vision_gpu_id`, `--device` naming CUDA0–CUDA3 once each, and tensor overrides limited to CPU or CUDA0–CUDA3. That validation belongs to the argument-vector path: an environment-configured configuration validates instead that its profile leaves the text cards as the container's leading indices (`0,1,2,3` for a solo configuration, `0,1` for a two-card one) and places the encoder at the index the shared card is appended at. A paired configuration can still never place text tensors or drafts on the vision GPU.

Transitions:
- **Into a solo configuration.** The controller drains and waits until everything loaded is idle. It stops and removes every container of a model of this host that the solo configuration does not name — on Rosalina that is `everyday`'s container `qwen38-nighttime` (removal keeps its restart policy from reviving it on reassigned GPUs) — then starts the solo model and publishes a catalog with one model in it. A request for a service ID nothing loaded publishes is answered from the catalog's `offline_services`, not by alias substitution. `flash-next-strata-solo` publishes no offline service, because its own model answers `daytime` and `nighttime`.
- **Back to a configuration that names two models.** The models of the target come up one at a time, in the order its `models` list names them — every such file here names the model it is named after first, and the list's order is what the load follows — so the model the configuration is named after is recreated first, the solo container has released every GPU before the model loaded beside it asks for cards, and that second model comes up last. The second model's in-memory prompt cache does not survive.
- **The arithmetic of the window, for every switch.** A switch is not a patch applied to whatever happens to be loaded. Selecting a different configuration replaces it: `changed_services` is every service of the target, every one of them is asked for with `--force-recreate` — a process quietly carried over from another configuration is exactly what this runtime refuses to have to reason about later — and they come up one at a time in the order the `models` list names them, so a launch takes the memory it was sized for before the next one asks for cards that may still be busy. The pause is therefore the full load time of the target configuration — **always**, including the case where the two configurations share a model and the shared model's own launch is byte-identical in both bundles. There is no shorter case any more: nothing in the overlap is kept serving, and no switch is a "one model reload". Only selecting the configuration that is already running, with nothing drifted, costs nothing, and it says so by returning `already_active` without draining. Budget a window with that number in it.
- **Failed switch.** Recovery asks for every service of the release being restored, and deliberately without the force: bringing the previous release back serving is the whole job, so Compose recreates only what is not already the right container. They come up in the order that release names its models, and stops anything this host runs that the restored configuration does not name, including a model the failed target had started. Nothing the failed target brought up is left holding memory the restored models were sized for.
- **Drift.** A container of a model this host's registry could start, running while a configuration that does not name it is active, is not a second half of anything: it is a leftover competing for memory, and every service of the active bundle is reported unhealthy with `competing backend running: <container>`. The next apply removes it.
- **Status.** There is no second placement field to keep in step. `/api/status` lists `services` — what is loaded, on which cards, healthy or not — and the catalog's `offline_services` — service IDs this machine's registry offers that nothing loaded answers. A configuration whose model answers both `daytime` and `nighttime` leaves the second empty; one that stops answering a name it used to answer puts that ID in it. The page asks for confirmation before any switch that stops a model, naming the models that stop and the service IDs nothing in the target would answer.
- **Unchanged rules.** Nothing is refused for what it would do to a model. Stopping what the target does not name is the rule rather than an exception granted to a solo configuration, so switching into and out of one needs no special permission from the caller.

Qualification on 2026-10-06:
- **Bench Studio coding session, 2/2 passed:**
  - `daytime-flash-solo`: 80.7 tokens per second decode, median first token 0.88 s.
  - The two-GPU `daytime`, for comparison: 31.5 tokens per second and 3.78 s.
- **Fitted layout:** no layer overflowed to the CPU, and the model used about 63 GB of the four text GPUs.
- **Tuning method:** each change was measured against `daytime-flash-solo` with a fixed replay of a recorded Bench Studio session (48 requests, greedy, prompt cache on, about 18.5K generated tokens) and fixed-depth prefills of 8K, 32K, and 98K tokens. Repeating an identical configuration varied about ±0.5% in decode and ±1% in prefill.

| Change | Replay decode (tok/s) | Prefill 8K / 32K / 98K (tok/s) | Result |
| --- | --- | --- | --- |
| `daytime-flash-solo` (baseline, two runs) | 86.1, 85.7 | 1129 / 1058 / 926 | — |
| MTP depth 3 | 87.3 | 1170 / 1065 / 928 | Kept in `-tuned-mtp3` |
| MTP 3, `--spec-draft-p-min 0.6` | 72.1 | unchanged | Rejected |
| MTP 4, `--spec-draft-p-min 0.75` | 65.7 | unchanged | Rejected |
| `--batch-size 4096` | 85.9 | 1099 / 1055 / 925 | No effect: tensor overrides from fitting disable pipeline parallelism |
| `--lazy-mode off` (n-gram table page-cached in host RAM) | 86.1 | 1164 / 1077 / 938 | Kept |
| `--ubatch-size 2048` | 66.4 | 994 / 952 / 846 | Rejected: fitting no longer kept every expert on the GPUs |
| F16 K/V | 87.3 | 1140 / 1070 / 937 | Kept |
| Whole-layer split with pipeline parallelism, microbatch 512 | 90.3 (different output) | 964 / 914 / 831 | Rejected: slower prefill |
| Whole-layer split, microbatch 1024, pipelining off | 86.6 | 1141 / 1074 / 939 | Kept (deterministic) |
| Engine `qwen38-dual-43fe9c6` | 85.9 | 1152 / 1098 / 1004 | Kept |
| **`daytime-flash-solo-tuned`** (all kept changes, MTP 2) | **90.2** | **1206 / 1138 / 1038** | +5% decode, +7–12% prefill |
| **`daytime-flash-solo-tuned-mtp3`** | **94.3** | **1203 / 1135 / 1038** | **+10% decode, +7–12% prefill** |

- **Second, unseen workload** (29 later requests from another session, about 15K generated tokens): `daytime-flash-solo` 85.0, `-tuned` 91.0, `-tuned-mtp3` 95.2 tokens per second. Median prompt time was 801, 763, and 776 ms.
- **Why p-min lost:** `--spec-draft-p-min` raised acceptance (0.86–0.88) but cut decode by 16–24%. Stopping drafts early costs more steps than the cheap extra verification saves.
- **Workload sensitivity of depth 3:** it gains less on long, low-acceptance outputs. One 9,221-token answer in a Bench Studio session decoded at 61.8 tokens per second with depth 3, at 0.56 acceptance. `daytime-flash-solo-tuned` keeps depth 2 for that kind of workload.
- **Host RAM and lazy reads:** with lazy reads off, the 35.8 GiB table is held as page-cached host memory (Rosalina has about 98 GiB available in solo mode). Raising `--cache-ram` would not help single-agent work, because prompt-cache reuse already serves about 97% of each agent turn's prompt from the slot.
- **The new engine:** `qwen38-dual-43fe9c6` is llama.cpp `43fe9c64281ef735046adc025e9e7559a1f659a5` (2026-10-06, every CUDA CI job green). It adds:
  - MMVF for thin F16/BF16 matmuls at small batch (#29633)
  - whole-tile FlashAttention scheduling (#29435)
  - the tiled lightning-indexer kernel (#29901)
  - the k-pool graph-reallocation fix (#29958)
  - batch-independent CUDA graph dependency checks (#29986)
  - the MMQ fix for `n_expert >> n_ubatch` (#29941)
- **How the engine was built:** on the host from the unmodified `.devops/cuda.Dockerfile` with the `836d571` command, and the CUDA devel, CUDA runtime, and Node base images pinned to the digests of the `836d571` build. The receipt is under `~/ops/reports/20261006-llama-engine-43fe9c6/`.
- **Retired:** the one-variable experiment configurations were retired after measurement; this table is their record.

Host CPU use (2026-10-06): the first tuned profiles kept the shared `--threads 18`, and decode then used about 9–11 CPU cores where `daytime-flash-solo` used one. Measurements on Rosalina:
- **Cause:** engine `43fe9c6` alone reproduced it. On the older engine, the pinned layout, MTP depth, lazy mode, and `--poll 0` changed nothing.
- **Where the CPU went:** a scheduler trace (`GGML_SCHED_DEBUG=2`, verbosity 5) showed the decode graph's CPU input split gained `DUP` and `SET_ROWS` nodes for the new mixed embedding-and-token batch input (llama.cpp #29622), next to the token and per-layer embedding `GET_ROWS`. The work is microseconds, but it now runs as an 18-thread OpenMP region several times per decode step. Between regions, libgomp workers busy-wait, so 17 threads sat at about 57% each.
- **Proof that this is only waiting:** `OMP_WAIT_POLICY=PASSIVE` cut decode CPU from 10.7 to 1.05 cores at the same speed. `--threads 1 --threads-batch 1` also gives about 1.0 core.
- **No cost to speed:** on the session replay, both tuned profiles with one host thread produce identical output at the same speed: 93.2 against 93.1 tokens per second for `-tuned-mtp3`, with identical 221 s wall time. CPU fell from 2055 to 224 CPU-seconds, about 118 to 13 ms of CPU per generated token. Prefill speed is unchanged (1124–1132 tokens per second at 32K).
- **Why one thread is enough:** every expert is on the GPUs. The remaining host work is driving the GPUs (the main thread, about one core in every solo configuration) and the tiny input split.

Concurrency and context experiments:
- **Two slots.** A model may set `"parallel_slots": 2`, and only a model that owns every text card of its host may — two slots on half the machine would be a second model asking for memory the first was sized for. The renderer then passes `--parallel 2`, sizes `--ctx-size` for both slots, and keeps `--kv-unified-per-slot` and the catalog `context_length` at the per-request window. The controller verifies the slot count and each slot's context.
- **Router admission follows the slots.** The catalog publishes `max_active_requests` as the slot count and `total_context_length` as the window times the slots. LLM Router `a2f3406` and later admits two overlapping requests for such a model and queues the next. An older router rejects a two-slot catalog, and the switch then recovers to the previous configuration.
- **`daytime-flash-solo-tuned-mtp3-2slot`** (renamed `flash-next-solo-two-requests`, then retired on 2026-10-07; the two-slot capability remains): two 128K slots with q8_0 K/V, so the pool uses the same KV memory as one F16 slot, and a 512 microbatch. At microbatch 1024, a cold 32K prefill in one slot while the other decoded hit the same RTX 4080 `top_k` out-of-memory abort as F16 at 160K.
- **`daytime-flash-solo-tuned-mtp3-160k`:** the tuned profile with a 160K window and q8_0 K/V. With F16 K/V at 160K, the RTX 4080 kept about 0.8 GiB free, and a cold 32K–98K prefill aborted the backend. The CUDA out-of-memory error (`cuMemCreate`) came from the VMM pool in `top_k` (CUB argsort) for the sparse-attention indexer, scratch that the compute-buffer reservation does not include. Docker restarted the container, and no other backend was affected.

Measured on 2026-10-06, direct to the backend: two recorded Bench Studio sessions, A (48 requests) and B (29 requests), greedy, prompt cache on.

| Configuration | Single request (tok/s, A / B) | Both at once (tok/s each, A / B) | Total throughput, both sessions |
| --- | --- | --- | --- |
| `-tuned-mtp3`, one slot | 90.1 / 97.6 | (router queues the second) | sequential |
| two slots, microbatch 1024 | 83.2 / 95.4 | 50.5 / 56.2 | 90.7 tok/s against 75.8 back to back (+20%), then aborted on a cold 32K prefill beside a decode |
| two slots, microbatch 512 | 89.5 / 90.7 | 49.0 / 48.3 | 80.6 tok/s against 74.4 back to back (+8%) |

- **Why the second request is not free.** The low GPU utilization does not translate into a free second stream. Every step carries both sequences' MTP verification batches through the same four-stage layer pipeline and the per-sequence draft passes, so each request runs at about 55% of its solo speed and median prompt time rises 25–45%.
- **Prefill blocks the other slot.** A cold 32K prefill in one slot (37 s at 892 tokens per second) held the other slot to about 2 streamed tokens per second for its duration, with gaps of up to 2.5 s.
- **160K window (q8_0 K/V), no cost from the allocation itself.** Replay decode was 88.5 tokens per second, and prefill was 1236 / 1128 / 1030 tokens per second at 8K / 32K / 98K, matching the 128K F16 profile within its noise.
- **The cost of long context comes from using it,** with either window:

  | Context depth | Decode (tok/s) | Prefill (tok/s) |
  | --- | --- | --- |
  | 8K | 90.5 | — |
  | 64K | 56.5 (59.5 at 128K F16) | 1088 |
  | 120K | 36.1 (38.2 at 128K F16) | 991 |
  | 155K | 34.5 | 942 (165 s cold) |

- **128K headroom check:** `-tuned-mtp3` completed a cold 130K prefill without errors.
- **Routed two-slot acceptance** (LLM Router `a2f3406`, 2026-10-07), with no backend restart:
  - Discovery advertised `active_request_limit: 2` at 131,072 tokens each. Three short requests ran two at a time, and the third queued.
  - Two concurrent 60K cold prompts both completed (141 s for both).
  - A 120K prompt alongside a 32K prompt both completed. Free VRAM afterwards was at least 0.8 GiB on each text GPU.

## Strata solo configuration (flash-next-strata-solo-thinking-recovery)

The Strata model is an ordinary model of this machine, added 2026-10-11 as a trial: the same four text GPUs and the same 163,840-token window as the retired `flash-next-solo-160k`, but the model served by [Strata](https://github.com/Niko1221/Strata) instead of llama.cpp, from Unsloth's dynamic 4-bit `UD-IQ4_XS` quant (93,682,584,224 bytes, revision `38bb39ee97821de2c9009abb7e93950eec396e66`). It exists to answer one question: whether Strata's profiled expert caching beats llama.cpp's always-resident layout where llama.cpp is weakest, which is decode in a long context (measured below: 97 tokens per second at 4K falling to 35 at 128K).

**The XL sibling** (`flash-next-strata-xl-160k`, added and retired on 2026-10-15) changed exactly one
variable: the same model at `UD-Q4_K_XL` (111,334,654,784 bytes in four shards, not three) on the same
engine, the same four cards and the same argument vector, reached through `trial-xl`. It was a second
configuration rather than an edit to the served one so that the comparison was a configuration switch
in both directions and the measured quant stayed live underneath it. What it tested was expert residency, not
bit depth: 0.1.44.1 writes no `--resident-budget-gib` when the experts fit beside 16 GiB of working set
(77.0 + 16.0 = 93.0 GiB against 123.2 GiB of RAM here), which on paper puts every expert in RAM and
deletes the cold path measured at 30–60% below warm.

**It lost on every cell, and so did the hypothesis.** With residency verified — 71.73 GiB of experts in
RAM, no budget flag — `UD-Q4_K_XL` measured 7–15% slower decode and 41% slower prefill than the serving
`UD-IQ4_XS`, gaps 2–10× the 3% this instrument resolves, on identical answer hashes. Residency was the
wrong cold path: the binding constraint is RAM→GPU PCIe streaming, which fatter experts worsen, and
residency only deletes disk→RAM reads. Decision: keep `UD-IQ4_XS`, do not re-run for speed. Full record
with data, timeline and audit at `ops/reports/20261015-strata-xl-trial-result/`; the 112 GB of shards and
workspace were released with the profile. Two things it found stay in source: sharing one engine across
two quants is what forced the ready marker in `provisioning` to stop naming a quant (see `ready_files`
in `runtime/provision.py`), and `$STRATA_ALLOWED_HOSTS` is how a Strata profile names the hosts its
server will answer to (see `tests/test_config.py`).

- **Its service IDs.** It declares `"aliases": ["local-active", "daytime", "nighttime"]`: those are the IDs a client sends for it — `GET /v1/router/capabilities` reports `models[].service`, and `POST /v1/chat/completions {"model": "daytime"}` resolves to this backend. It was added on 2026-10-11 under `trial`, its own ID and nobody else's; the 2026-10-15 rename came with the three contract IDs, because a solo configuration replaces the model those clients already address rather than adding a second one, so the IDs they already send have to be answered from it. Selecting it is still an explicit act, and only the owner does it.
- **Nothing is left unanswered.** Its catalog carries no `offline_services` entry: every service ID a client sends is answered by the model that is up, because this configuration declares `daytime` and `nighttime` on that one model instead of splitting the two names across two models. There is no second field to square that with — `/api/status` states what is loaded in `services` and what a client can no longer ask for in `offline_services`, and one configuration naming one model that answers both names is simply the case where nothing is missing. A configuration that *stopped* answering a name this host's registry offers is what puts an entry there, and the entry's reason is `not_loaded_by_this_configuration`. The IDs are unioned across every configuration of this host that loads the model, so a name offered only by a configuration that is not the one running is still reported — the 256K launch of a model and the two-card launch of the same weights answer different names, and a client holding either is told the truth about which one is up.
- **Two properties, both tested** (`tests/test_config.py`, `ServiceIdentityTests`). Every selectable configuration has to publish a service alias a contract client can address: LLM Router names an entry by the first of its aliases that is not the compatibility alias and otherwise falls back to the canonical ID (`src/capabilities.js`), and a client forbidden from sending canonical IDs cannot ask for such a model at all — a backend that is healthy, selected, and impossible to reach. That hole existed: the configuration published `aliases: []` from 2026-10-11 to 2026-10-13 and the primary client on this machine had no model while it was selected. The other half is that a service ID is answered by one model at a time: the catalog is published from the selected configuration alone, so `daytime` never resolves to two backends. Since 2026-10-28 that guarantee is each machine's own — a machine publishes the catalog of the configuration it selected, and it is each record's `hosts` and per-model service IDs that decide whether two machines answer the same name. Daisy answers `daisy` and never `daytime`, so the shared router has one backend behind `daytime`; a machine that claimed `daytime` too would put two backends behind one contract name, and nothing in this repository can stop it, because the names now live in the records.
- **The `c3a342b` requirement is dated.** That is the revision that stopped requiring a published catalog's default entry to declare the `local-active` compatibility alias: the empty alias list this configuration carried from 2026-10-11 to 2026-10-13 was only publishable because of it. A router older than that refuses such a catalog as `INVALID_MODEL_CATALOG` — at publication, so after the drain, with the prior catalog written back and the switch restored rather than the host left drained. Publishing `local-active` directly means any router revision accepts this catalog.
- **Engine** `strata-296b59d2f73c` (since 2026-10-15): Strata `v0.1.44.1` at `296b59d2f73c8f04a805df29c2fa97655adace78`, image `local/strata:296b59d2f73c` (`2c6b8332effd…`), compiled for `sm_86,sm_89` on `nvidia/cuda:13.0.0-devel-ubuntu24.04` (`1e8ac7a5…`). No weights are in the image: it reads the mounted revision. It is built on this host because upstream's releases ship Windows zips only; the build is `ops/strata-build/build-image-0.1.44.1.sh`, one overlay layer above their own Dockerfile, receipt `ops/reports/20261015-strata-engine-0.1.44.1-build/`. The configuration moved to it from `strata-7695859aa13a` (`v0.1.43` at `7695859aa13a`, image `8d852ef69ad6…`), which stays registered while the candidate is under evaluation.
- **Engine `strata-vision-296b59d2f73c`** (since 2026-10-16): the same revision with its image encoder compiled in, image `local/strata:296b59d2f73c-vision` (`79fc1949f635…`, the image before it kept as `local/strata:296b59d2f73c-vision-pre-cvec`), built by `ops/strata-build/build-image-0.1.44.1-vision.sh` with `--build-arg BUILD_VISION=1` and this repository's `runtime/overlay/` as the layer on top, receipts `ops/reports/20261016-strata-vision/`, `ops/reports/20261017-strata-sampling/`, `ops/reports/20261017-strata-tool-call-recovery/`, `ops/reports/20261018-strata-vision-context/`, `ops/reports/20261018-strata-vision-rope/` and `ops/reports/20261020-strata-vision/`. `BUILD_VISION` is decided at build time and is not a runtime switch, so one revision is two images and two engine entries, and undoing the encoder is a profile change rather than a rebuild. The overlay is what makes the encoder's card declarable at all: it moves upstream's entrypoint aside as `docker-entrypoint.upstream.sh`, writes `vision.cuda_device` from `VISION_DEVICE` into the run config that entrypoint is about to start, and execs upstream unchanged — behaviour pinned by `VisionEntrypointOverlayTests`. Since 2026-10-17 it writes two more things into that same file: the `sampling` block named by `SAMPLING`, and the top-level `tool_call_recovery` boolean named by `TOOL_CALL_RECOVERY`, which is what makes either of them declarable at all — neither has an argument in the engine. Since 2026-10-18 it writes the session window and the position ring, and since 2026-10-20 it writes the three settings that had reached this box as hand edits inside the workspace: the per-card `VRAM_RESERVE_MIB`, the fitted direction named by `CONTROL_VECTOR` with its `CONTROL_VECTOR_SCALE` and `CONTROL_VECTOR_LAYERS`, and the durable `STRATA_LOG` path — overlay facts 9-11. The vector is written by its own function and not through `edit_args` because `--control-vector-layer-range` is the one two-value argument here, and all three leave the file alone when the profile states nothing, which is what makes the rebuild safe for the configuration in service (`test_a_stated_nothing_leaves_the_workspace_exactly_as_it_found_it`). The tag was rebuilt for the second of the two on 2026-10-17; the image before it, which is what a container runs until the revision that pins the new id is deployed, ignores `TOOL_CALL_RECOVERY` the way it ignored `SAMPLING` before its own rebuild. The overlay is baked into the image and not mounted, so any change to it is a rebuild of this tag, a new `image_id` in `shared.json`, and a receipt naming the sha256 of the entry point that went in: the controller refuses a container whose image id is not the one the engine entry states, so those three move together or the boot does not happen. The encoder's weights are ISTA-DASLab's `mmproj-Qwen3.8-Flash-Next-BF16.gguf` (907,543,008 bytes, revision `ed59f92082b1e93c0e96d60a8b11aab089b52f09`), mounted beside the shards because `setup.py` looks in `GGUF_DIR` before it reaches for Hugging Face, so a fresh workspace still needs no egress.
- **What 0.1.44.1 was expected to change, and what it was not.** It was *not* taken for draft-acceptance work: the only drafter changes in 0.1.44 are AMD RDNA4-only, and 0.1.44.1 is a hotfix whose notes state its answers are byte-identical to 0.1.44, which makes the answer-hash gate a clean pass/fail. What it carries that this box can use is `STRATA_COMMIT_BATCH` (one commit-graph launch per layer kind, on by default, bit-identical) and the sm_86 dense-Q8_0 row-per-block path (+2.8-3.8% decode on UD-Q4, and two of the four cards are sm_86). It is also the enabler for `UD-Q4_K_XL`, which 0.1.43 still calls experimental and whose full-residency budget rule does not exist there.
- **One trap this version sets.** 0.1.44's `setup.py` writes `STRATA_HC_Q8=1` into the config's `env` block for Unsloth files on NVIDIA. That is the lever this house measured at decode +1.1% and **prefill -8.2 to -15.5%**, first token 9-18% slower, and answers changed, and reverted on 2026-10-14. A persisted engine config keeps it off; a config regenerated by `setup.py` (a fresh container, or `REINSTALL=1`) does not. Check the `env` block after any cutover that regenerates it.
- **It is not configured by flags.** The container's entrypoint reads its settings from the environment and writes its own engine config, logs and installed state. The engine therefore declares `"interface": "environment"` plus a map from each configuration argument to the variable the entrypoint reads, and is rendered from its own arguments alone; the llama.cpp vocabulary, the per-slot KV flags, and the artifact-only mount list are not applied to it. What follows from that, and what stayed:
  - The service has an empty command, `read_only: false` (its config link and logs go under `/opt/strata`), and one writable bind: `ai/strata-trial/data` at `/data`, where the engine keeps its expert pack, its MTP draft layer and its own logs. Every model file stays a read-only bind, and the mount check in `observe` now honours each mount's own read-only flag instead of assuming all of them are.
  - `GGUF_DIR` is derived from the mounted model path and `CONTEXT` from `context_tokens`, so the engine cannot be pointed at a revision the configuration did not checksum.
  - Its health and idle checks are unchanged: Strata answers `/health` and `/slots` in llama.cpp's shape. Its window is checked against the published configuration instead of the argument vector, the bounded generation probe runs in the OpenAI chat dialect (there is no `/completion` and no `/tokenize`), and the published output-policy record says `docker-inspect-env` because there is no argv to read a ceiling out of.
  - A fresh container reads all 94 GB of its shards, prepares its pack and installs its draft layer before it answers a health check, so the engine names its own readiness window (3600 s, and the same start period on the healthcheck) instead of inheriting the 450 s llama.cpp waits.
- **An engine's container settings are merged over the house ones, never in place of them.** This is the lesson of the trial's first switch attempt (2026-10-11, `ops/reports/20261011-strata-trial/FAILURE-20261011-switch.md`): the engine entry declared its own `container_defaults` — entrypoint, root, ulimits, healthcheck — and those *replaced* the shared defaults, so the service arrived with no restart policy, no init, no logging and no pull policy, and the observer died on `KeyError: 'restart'`. It failed closed, 93 GB of artifact checks in and no container touched: the active configuration never moved and nothing was stopped. Three things follow, and all three are in the code now: engine defaults are deep-merged over the shared ones before the configuration is merged over them (`merge_settings`); every rendered service is checked against `CONTAINER_CONTRACT` at render time, so a service that cannot state how it runs is a configuration error at deploy rather than a crash at switch; and `observe` reads every expectation with `.get()`, so a bundle that lost a key produces the named drift reason instead of an exception. The same observation pass runs over the four llama.cpp profiles with no new reasons, and they render byte-identically to the revision they were deployed on.
- **What the backend answers is checked, and a mismatch says what it saw.** At the pinned revision `/health` replies `{"status": "ok", "max_context", "model", "images", "api_key", "loaded", "service": "strata"}` and `/slots` replies a list of `{"id", "n_ctx", "is_processing", "n_prompt_tokens"}` — one entry per slot, or `[]` while the engine is not loaded. `n_ctx` is the window the *engine* loaded with, which is not necessarily the one asked for, so a window mismatch now records `slot_window` (`contracted`, `reported_context`, `loaded`) in the observation as well as the `slot context` reason: a backend that came up on a smaller window is permanent and must be readable, while an empty slot list is one still loading, and those two otherwise look identical while the switch sits out its health timeout.
- **Pre-flight that needs no switch and allocates nothing:** `docker run --rm --user 1000:1000 --gpus all --entrypoint /opt/strata/.venv/bin/python local/strata:7695859aa13a setup.py --check --yes` reports the engine's own verdict on the machine without installing or downloading anything (`ops/reports/20261011-strata-trial/preflight-strata-check.log`, 2026-10-11: all five cards usable, `[ok] RAM: 123 GB`, `[ok] PCIe: 3.0 x16`, `[ok] CPU … (AVX2)`, and `UD-IQ4_XS needs ~48 GB RAM: fits with 55 GiB of its experts in RAM, the rest read from the SSD`). It is not a preview of what the configuration will do — the configuration hands it four cards and its own settings.
- **Build** (host `ops/strata-build/`, receipt in `ops/reports/20261011-strata-trial/`): clone, `git checkout` the pinned revision, then their own Dockerfile with `--build-arg CUDA_ARCHITECTURES=86,89 --build-arg BUILD_VISION=0` (the profile served text only, until the encoder image above). One overlay layer is added on top: `chmod a+w /opt/strata`, plus the OCI `revision`/`source` labels the controller pins against. The engine's `BUILD.json` inside the image reports `archs [86, 89]`, `vision none`, `version 0.1.43`. The `-vision` image is the same recipe with `BUILD_VISION=1` and `runtime/overlay/` added as a second layer; its `BUILD.json` reports `vision gpu`, and that build script refuses to tag an image whose `/opt/strata/engine` has no `strata-vision` in it, because an image without the encoder starts, serves and reports healthy exactly as one with it.
- **This backend runs as the image's own user, and not as the deployment user** (since 2026-10-12; every other backend in the house keeps the unprivileged `1000:1000`). The `chmod a+w /opt/strata` above is not enough: the engine installs its Python packages into `/opt/strata/.venv` on first start, which the overlay left root-owned at 755, so as the deployment user it died 1.3 seconds in with `PermissionError: [Errno 13] Permission denied: '/opt/strata/.venv/.strata-pip.json'`. It is stated as `runs_as_image_user` on the engine entry, which renders the service with no user at all, and the observer accepts the empty string the daemon reports for it as matching. This is a wider grant than anything else the controller starts — the container gets the image's privileges — so it is on the engine, where it can be read and removed, and not inferred.
- **The family it is told to use is `unsloth`, not `qwen`** (changed 2026-10-12, after two runs that produced nothing). The staged shards are Unsloth's UD-IQ4_XS; with `FAMILY=qwen` the setup stops at its second step — `[X] Qwen3.8-Flash-Next has no UD-IQ4_XS model file`, `Setup stopped.` — and the container exits in a second, which from a terminal watching a counter is indistinguishable from a very slow model. With the family the engine itself names for that quant, setup reaches step 5 and starts hashing the 94 GB already on disk instead of downloading anything.
- **Cards.** `GPUS=0,1,2,3` and `LAYER_SPLIT=auto`: the four LLM cards, placed by Strata by free VRAM, and unchanged since the first boot. `CUDA_VISIBLE_DEVICES` is `0,1,2,3` on a host with no shared vision GPU and `0,1,2,3,4` on one that has one — the renderer appends the fifth card, and `VISION=yes` with `VISION_DEVICE=4` starts the encoder there. The container numbers the cards it was given in the host's bus order, so index 4 is the RTX 3080 and the encoder's own child process is started with `CUDA_DEVICE_ORDER=PCI_BUS_ID`; that is why the renderer appends the shared card last and derives the encoder's index from the number of text cards the configuration reserves, rather than reading `vision_cuda_device` from the host -- a host whose shared card is not the highest bus states a `bus_order`, and the encoder is placed at the ordinal its bus holds. The host states the solo number for a reader, and one host integer can never name both the four-card layout and the two-card layout this host can now serve. With the encoder the catalog publishes `input_modalities: ["text", "image"]` and `capability_profile.vision: true`; without a vision GPU on the host it publishes text, which is what the backend serves. `memlock` is unlimited and the stop grace period is 180 s. It never co-resides with a llama.cpp backend: selecting it stops every model of this host its configuration does not name — on Rosalina, the abliterated Q6_K model of the pairs — and starts its own model in their place.
- **Not enabled in the configuration:** `--calibrate` and any auto-tuning, and a second slot. `VISION` is stated `no` by the profile and turned on by the renderer on a host that names a vision GPU. The strict-determinism measurements (single-thread, cache-off) belong to the benchmark harness, not to the served configuration.
- **What `output_policy: unrestricted` means here.** The house contract requires it, and it is true in the sense it is used: the deployment sets no server-side output ceiling. It is **not** a claim that this quant produces unrestricted content: `UD-IQ4_XS` is Unsloth's dynamic quant of the official Qwen release, not an uncensored variant, so `nsfw` stays `false` and a warning to that effect ships with the catalog entry. It has not been attested on the trial quant.
- **Retention, bounded when it was created** (the rule is repeated in the configuration's `retention` block, and since 2026-10-18 it is stated once, on `flash-next-strata-solo-thinking-recovery`, for every configuration that shares this engine): the image — keep exactly the registered tag for as long as any configuration of this engine is registered, superseded tags removed reference-aware and never by a blanket prune (the 0.1.44.1 evaluation is the one exception, and a dated one: two Strata tags are registered from 2026-10-15 until the candidate is decided, when the losing entry and its tag go, reference-aware); the model revision — retained only while a configuration that mounts it is registered, then it is an ordinary library revision under the normal pass; the workspace `ai/strata-trial/data` — bounded by the engine and removed when the last configuration that mounts it goes; retiring a variant releases nothing it shares, which is what made it safe to retire three of the five Strata names on 2026-10-18 while a sibling went on mounting the same 94 GB of shards; reports — `ops/reports/<date>-strata-trial`, following the existing reports aging. Root filesystem headroom is checked before and after the download (the 85% warning line in the house maintenance pass); at staging it was 434 GB free of 938 GB.
- **Before selecting it:** see [the switch preparing the trial](#the-switch-prepares-the-trial-itself-and-what-the-measurements-still-do) — the switch builds the workspace itself, beside the serving model, before it drains, and waits for the engine's actual answer; the page shows on the configuration what the selection will do, and a refusal, if there is one, comes with the evidence it rests on. The circuit breaker for the trial, agreed with the owner: any sustained state under 8 GiB MemAvailable or under 150 MiB free on any of the four cards is expected behaviour for a 94 GB model on 123 GB of RAM and is the signal to switch back, not an incident to debug. Switching back **is** the rollback; teardown is removing the configuration and then the image reference-aware.
- **Baseline measured on 2026-10-11 from the running `flash-next-solo-160k`** (same probe, prompt set and method the trial will be measured with; three distinct prompts per length, greedy, 256 new tokens, direct to `127.0.0.1:18080`; `ops/reports/20261011-strata-trial/baseline.jsonl`):

| Prompt tokens | First token (s) | Prefill (tok/s) | Decode (tok/s) |
| --- | --- | --- | --- |
| 4,096 (4,141–4,150) | 1.44 / 3.10 / 3.41 | 1,216–2,882 | 88.2 / 97.0 / 97.3 |
| 16,384 (16,444–16,462) | 14.09 / 16.94 / 17.20 | 957–1,167 | 78.2 / 82.3 / 84.3 |
| 32,768 (32,840–32,862) | 2.77 / 3.55 / 32.25 | 1,019 (cold); 9,261–11,851 (prefix-cached) | 68.7 / 69.7 / 72.6 |
| 131,072 (131,116–131,348) | 137.2 / 137.7 / 138.8 | 946–956 | 35.4 / 35.5 / 35.9 |

  The three prompts of one length share their filler, so the 32K row shows both a cold run (1,019 tok/s) and prefix-cache hits (9,261–11,851) rather than three comparable prefills; the 16K and 128K rows are cold. The trial must be read the same way, cold run against cold run. Nothing here was estimated: every number is one recorded request.
- **Open questions the trial still has to answer**, stated at creation: how long the first start actually takes (the pack plus the ~6 GB draft download, which needs Hugging Face egress and is the engine's own mtp/rt form, not the `mtp-*.gguf` heads in the library) — since 2026-10-12 this one is answered: the first-start state builds in under ten minutes beside the serving model, and the switch does that build itself before it drains, waiting for the engine's real answer afterwards; whether `--vision no` in a `BUILD_VISION=0` image changes anything the router or `/v1/models` reports — answered 2026-10-16 from the other direction: the router reads the published catalog and never asks the engine, so what a client is offered is what the renderer knew, and the answer is what made the encoder image worth building rather than switching the flag. Narrowed since: the numbering question only decides *which of the four* is card `0`, because the container is given exactly the four reserved UUIDs and `GPUS=0,1,2,3` asks for all of them — the pre-flight shows the host enumerates 0=RTX 3080 Ti, 1=RTX 4080 SUPER, 2=RTX 3090, 3=RTX 4080, and `LAYER_SPLIT=auto` places the layers by free VRAM whichever end of that list is which.

## The switch prepares the trial itself (and what the measurements still do)

The trial was switched to four times on 2026-10-12. The first attempt failed on merged container settings. The second (01:12) got the container up and spent its whole readiness window inside the engine's first-boot work — reading 94 GB of shards, building the expert pack, installing the draft layer — never reached `/health`, and was abandoned with the router drained. The third (17:42) was the first to get the switch past the drain: the engine's server came up and its own health check passed while the model was still reading, so Docker — and `up --wait` — called the load done in about two minutes, the controller's one-shot verification saw the slot list still empty, aborted the switch, and the restoration put the previous profile back in 43 s. The fourth (18:47, with the wait in place) proved the wait: the switch re-observed on its own cadence while the engine reported it was reading, and when the engine stopped itself mid-read with the cards free and the kernel quiet, the switch failed at once instead of spending the window, and the restoration put the previous profile back in about two and a half minutes. The engine's own account of the stop was in a log inside the container, and the restoration deleted it — so the failure record now carries the state, the exit code, and the last words itself, read while the container still exists. The readiness window on this engine was never a measurement; it was 3600 s because that was a plausible number, and `up --wait` was not the thing that waits it out.

What the host measurements then showed, 2026-10-12:

- The first-start state — the 94 GB shard verification pass, the expert pack, the MTP draft — is written in **under ten minutes** (559 s to the point of no return, 7.9 GB into `/data`), and the served model never noticed: `neighbour_slots_max_seconds` 0.003 s against a 0.002 s baseline, its health never leaving `healthy`, card memory unmoved, MemAvailable flat at 66 GB. **Packing beside a loaded model is not the danger; the load is.** Once the state exists the engine immediately reads the whole model onto the four cards, and with llama.cpp holding them it dies exit 1 at `starting the engine: reading the model's weights`.
- The two runs before that never built anything at all: the engine exits in 1.3 s when the profile names the wrong family for its files (`--family unsloth`, not `qwen`), and as the house user it cannot write its own image's venv (`PermissionError: /opt/strata/.venv/...`), so the engine entry states `runs_as_image_user` — a wider grant than the house's, stated on the engine rather than inferred. And when it did build, the run waited for a ready file under the name the other family would write: the declaration is now a pattern (`config/strata-*-ud-iq4_xs.json`), the receipt records the path it matched as `ready_paths`, and a container that stops by itself ends the run in seconds with its own last words in the receipt (`container_log`) instead of being polled for two hours.

The design that grew out of that: **selecting the configuration is the operation.** A switch to a self-provisioning engine

1. **builds the workspace itself, before the drain** — the half that is safe beside a loaded model (measured above), in its own `preparing` phase, through the same throwaway project the read-only tool uses: same image, entrypoint, arguments, environment, user, binds and four card reservations, different container name and published port, service aliases dropped, its own project name so teardown can only ever reach its own leftovers. If the engine cannot build the workspace, the switch stops at the edge of the transaction: no drain, no touched backend, and the error carries the engine's own last words.
2. **drains and loads as any switch does**, waiting for the engine's actual answer. An engine like Strata answers `/health` with `status: ok` from server start — the model state rides in its `loaded` field, and `/slots` returns nothing until the read completes — so Docker being healthy is not the model being loaded, and `up --wait` alone is not the wait. `readiness_wait_seconds` is the bound on the controller's own re-observation (every 15 s) until the slots report the contracted window. A loaded engine on the wrong window, or any other drift, is not waited out: the failure record carries the per-service differences, the slot window the engine reported, and — when the engine stops by itself, the one failure that leaves no health and no slots behind — the state, the exit code, and the engine's own last words, read while the container still exists because the restoration that follows removes it. The switch's bounded-generation acceptance still has to pass.
3. **records the boot it just waited** — the seconds the switch waited become the receipt's `warm_boot_seconds` / `healthy_warm_boot` (`via: switch`), so after one successful switch the measurements exist without anyone having taken them.

The only refusals left are the ones the machine's evidence backs, and they happen before the drain:

- a warm boot that was measured and **failed** (`never completed a warm boot from its own workspace`) — the honest move then is to fix or retire the configuration, not to spend a drain and a restoration relearning it;
- an engine that **stops itself at startup** — a configuration fault, reported in the words the engine gave.

Everything else is a **note**, not a refusal: `python3 -m runtime gate --profile <name>` (read-only, nothing locked, nothing drained, exit 1 only on a refusal) reports `reasons` and `notes` — the workspace still needs building (and how long the last build here took), a readiness window thin against a measured boot — and the page shows the same verdict on the configuration itself, from the per-configuration `reasons`/`notes` in `/api/status`, before the selection is made. A thin window is worth knowing; it is not paperwork, because the switch waits for the answer and the recovery path stands behind a switch that turns out to be wrong.

The read-only tool remains for evidence and diagnosis:

```sh
docker exec local-ai-runtime python3 -m runtime provision --profile flash-next-strata-solo-thinking-recovery
# build phase: throwaway project, beside the serving backend; nothing stopped

docker exec local-ai-runtime python3 -m runtime provision --profile flash-next-strata-solo-thinking-recovery --phase warm
# boot phase: refuses while anything is serving; it never stops the serving backend to get the cards
```

Runs from the tool and runs from a switch merge into one receipt, `.state/provisioning/flash-next-strata-solo-thinking-recovery.json`: engine tag and image id, workspace, ready files, `provision_seconds`, `warm_boot_seconds`, `healthy_warm_boot`, `pack_bytes`, `disk_free_bytes` before and after, `neighbour_healthy`, `neighbour_slots_max_seconds`, `ready_paths`, and every run with its samples and `via` (`cli` or `switch`). A receipt counts only for the image id and workspace directory it was taken with, so a rebuilt tag or a moved workspace invalidates it. The health answer is read from the container's **name on the router network** — the route the controller uses for every backend — with the published loopback port as fallback; `health_via` records which one answered, because a measurement taken through a route that does not exist would report an engine that never came up.

Teardown between attempts is `compose down` on the provisioning project name and nothing else — never a blanket prune, and never the serving stack's project.

## What the trial measured in its first day of real traffic (2026-10-14)

Sources, all of them the machine's own words: the engine's durable log `ai/strata-trial/data/strata-engine.log` (**771 served requests** from one boot, 11 hours of live agent traffic), the config the engine generated for itself, `/v1` engine info, and `tools/strata_bench.py --long` recorded as `data/bench-results/baseline-2026-10-14/`. Nothing below is estimated; every number is one recorded request or one engine line.

- **The layout the engine chose** (boot lines): `layer split auto: K=5,26,37`, so CUDA0 (RTX 3080 Ti) runs layers 0–4, CUDA1 (the RTX 3090, 23.56 GiB) layers 5–25, CUDA2 layers 26–36 and CUDA3 layers 37–47 plus the head — **predicted 27.5 ms per decode window**, with "the caches hold 16571 of 24576 profiled pairs (**~96.5% of the routed mass**), best of 15180 placements". Expert cache `auto`: **16,420 resident experts, 37,877 MiB** across the four cards (1,895 / 7,563 / 3,812 / 3,150 slots).
- **The storage hierarchy is not in the serving path, and the RAM budget is over-provisioned by design.** Setup asked for `--resident-budget-gib 55` (the pre-flight's "fits with 55 GiB of its experts in RAM, the rest read from the SSD"), and the engine allocated a **32.90 GiB** page-locked complement instead — because the GPU tier already holds everything but 18.44 GiB of experts. Across all 771 requests: **`0 blob reads from the file`**, and cumulative **expert cache hit rate 98.84% over 367,631,500 lookups** with 0.0% of routed experts read over PCIe. KV is `k8v4` with `--kv-resident 32768` and streaming on: **96.96% of 17.2 M block reads hit VRAM** in the longest sessions.
- **PCIe is fine.** The probe reports 8.0 GB/s host→device and sets `pcie_frac 0.22` (default 0.55), which makes a cache miss cost ×2.51; `nvidia-smi` shows all four cards at **Gen3 x16**, so the probe is the measured single-stream direction and not a lane fault. Speculation is `--spec 4 --spec-min-p 0.5` on an 835 MiB draft layer, accepting 73–76% in production.
- **What were hand edits now have a route, and this configuration still uses the hand edits.** `strata-unsloth-ud-iq4_xs.json` differs from its own `.bak-original` by `allowed_hosts`, the durable `log` path, and **`--vram-reserve-mib 2048`**, and by the control-vector block added on 2026-10-15 (`--control-vector-scaled`, `--control-vector-layer-range 4 44`, `--cvec-mode project`, `--cvec-dir per-layer`). Since 2026-10-20 the entry point can write all of those from a profile's environment (overlay facts 9-11), but **this profile does not state them** — it is the configuration in service, and criterion for touching it is a drain it does not need. So they remain workspace edits here, surviving because nothing has reinstalled, and `flash-next-strata-two-card-iq4-xs` is the configuration that does state them, because a trial is where a declared setting belongs and the reason a rebuilt image with three new facts in it is safe under this configuration is `test_a_stated_nothing_leaves_the_workspace_exactly_as_it_found_it`: an unstated fact leaves the file alone. See the reachability note below.

**Decode is flat in context, which was the trial's whole question.** 620 requests that generated at least 120 tokens, bucketed by prompt size:

| Context | n | median | p10 | p90 | draft accepted |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0–8K | 20 | 112.0 | 97.4 | 150.7 | 90% |
| 8–16K | 19 | 114.7 | 106.3 | 137.5 | 76% |
| 16–32K | 42 | 116.8 | 103.3 | 129.4 | 73% |
| 32–48K | 27 | 113.4 | 101.9 | 130.3 | 74% |
| 48–64K | 82 | 112.1 | 101.6 | 124.1 | 74% |
| 64–80K | 140 | 110.8 | 99.1 | 125.7 | 75% |
| 80–100K | 179 | 108.4 | 99.1 | 120.6 | 73% |
| 100–131K | 112 | 107.8 | 98.1 | 117.5 | 73% |

**−3.8% from the shortest bucket to the longest**, against the llama.cpp baseline above that fell 97 → 35 on the same cards; longest prompt served 129,025 tokens. Strata's profiled expert caching plus KV streaming does remove the long-context decode collapse. That is the answer the profile was added to get.

**The two sides of that comparison were not decoded alike, and since 2026-10-17 they no longer are on this box either.** None of the 771 requests carried a sampling parameter, the router forwards an omitted temperature as omitted, and with no `sampling` block in its run config Strata answered every one of them greedily — while the llama.cpp models answer a request that sends none at their server default of `--temp 1.0 --top-p 0.95 --top-k 20 --min-p 0.0`, which is the model card's thinking-mode set. The shape of the two curves, flat against collapsing, is the finding and is nothing to do with sampling. The absolute gap is about 6% wider in Strata's favour than a like-for-like pair would show, because greedy is the faster of the two and this engine pays for sampling in draft acceptance; the model in service now decodes at the card's set, so a future measurement of the same buckets is the like-for-like one and this table is the greedy arm. See the sampling paragraphs under [Strata solo configuration](#strata-solo-configuration-flash-next-strata-solo-thinking-recovery).

**The floor lives in the tail, not in the median.** Overall decode median 110.7, p10 99.7, p90 124.9, max 155.5 — and **65 of the 620 long generations (10%) fell below 100 tokens per second**, with p10 at 98–99 in every bucket above 64K. The owner's reading of "108–109" is the median at working context. There is no 8% of headroom to spend on a longer session: **the tail is already at the floor**, and the useful work is raising it.

**Prefill, not decode, is where this machine spends its time: 12,487 s of prompt processing against 5,656 s of generation (2.21×), and 11,577 s of that prompt time — 94% — is in requests that reused less than half their prompt.** Fresh-prompt throughput rises with the size of the read (879 tok/s at 4K, 1,685 at 16K, 2,171 at 32K from the recorded suite; 2,415 median on 50K+ fresh reads in production), and small reads are poor: 241 tokens cost 0.92 s and 917 cost 1.90 s, because the engine chunks prompts at 8,192 tokens (`prompt chunk auto: 8192 tokens, a 96-slot ring`). The bench's own agent-session cache hit is 68.8%.

**That 94% is upstream's benchmark and this box does not reproduce it.** It is quoted from the engine's own tip text -- `setup.py` advertising the conversation cache as saving "re-reading ~90% of their prompts (#882 #440)" -- and it was measured on upstream's workload. Measured here, over 7,196 requests and 75,911 s of prompt time in one model's own engine log, the default `--prompt-cache 6` is already giving back **88.3% of prompt tokens** (11,896,394 of 13,478,599), and what is left splits into two piles that want opposite things:

- **6.3% of prompt time (4,764 s) is a conversation being read again that has already been read.** Five prompt sizes revisited three or more times each, 207 requests, and the largest single line is one 126,614-token prompt read from scratch 54 times for 2,614 s. That is the pile a parked conversation is for, and it is 6.3%, not 94%.
- **25.5% of prompt time is a prefix cliff.** `reused` stops dead at one of three constants -- 11,563 / 11,221 / 11,225 tokens -- while the prompt it belongs to grows past 130,000, and not one of the 111 candidate runs grows monotonically, so it is not checkpoint eviction thrash: something above the checkpoint cache has decided these conversations have ~11.5K reusable tokens. Parking restores an exact prefix and buys this pile nothing. It is the largest single block of prompt time on the machine, and it is an open question rather than a lever.

Meanwhile 4,118 requests already reuse more than 90% of a prompt of at least 16K. Any claim about prefill saved on this box is quoted against those two numbers from now on, not against 94%.

**`bench.sh` is the instrument for the next round — for prefill, and not for decode.** `/opt/strata/bench.sh` is a wrapper for `tools/strata_bench.py --long`, which drives the HTTP API of the already-running server (`--url http://127.0.0.1:8080`, `--out` into the durable workspace) and takes about three minutes. It has been run three times against the live trial:

| | 15:28 | 17:05 | 17:25 (silent) | spread |
| --- | ---: | ---: | ---: | ---: |
| 4K prompt tok/s | 879.5 | 882.5 | 882.4 | **0.4%** |
| 16K | 1,684.9 | 1,693.3 | 1,694.5 | **0.6%** |
| 32K | 2,171.0 | 2,171.3 | 2,161.7 | **0.6%** |
| 32K first token (s) | 14.81 | 14.80 | 14.88 | **0.6%** |
| agent cache hit % | 68.8 | 68.5 | 68.8 | 0.4% |
| agent decode tok/s | 109.4 | 108.2 | 104.0 | **4.9%** |
| short-chat decode tok/s | 98.7 | 93.1 | 98.2 | 5.7% (range 64–140) |

**Prefill repeats within ±0.6% and decode does not repeat at all: 4.9% across three runs, and the silent run was the slowest of the three.** Pooling the 108 agent-decode samples from the three runs (64 to 146 tok/s, CV 17%) and bootstrapping the median puts the 95% interval at **±6% for the sample size this tool produces** — so at three runs the suite cannot resolve a 4% decode change, and route tail skip costs 4–10%. The cause is in the tool's own README: "the conversation uses the model's own replies, so token counts differ a little between runs" — different text means different draft acceptance, and acceptance drives decode directly (73–90% in production). It is a load generator, not a fixed replay.

**What that means for the protocol is a split, not a verdict.** The conversation-cache and prefill experiments are prefill-shaped, so this suite is the right instrument for them and its ±0.6% is sharp enough to see them. The decode levers — pipeline windows, route tail skip, adapt-async — need a replay that resends identical text so acceptance is held constant, which is what a recorded Bench Studio session does and what `strata_bench.py` deliberately does not. Two cautions stand regardless: the short-chat decode cell spans 64 to 140 tok/s and is no signal, and the suite's `quality` subcommand computes nothing — it writes two temperature-0 answers out to be read by a human.

**One method rule, learned the hard way.** The engine under test is the engine answering the session that runs the test, so any prose generated while the suite runs is load on the measurement. A run is taken with the session silent, in one blocking call, and the log window either side is then audited for foreign requests — the silent run's window held 40 requests, all of them the suite's own, with no large one among them.

**The fixed replay is that missing instrument now, and this is what it measures.** `scripts/strata_replay.py` resends identical greedy text so draft acceptance is held constant; recorded 2026-10-14 as `data/replay-results/replay-baseline-2026-10-14-1922/`, five cells over six rounds with the first round reported apart as cold:

| cell | warm decode | 95% CI | prefill | first token | acceptance |
| --- | ---: | ---: | ---: | ---: | ---: |
| code-4k | 164.0 | [162.8, 165.1] | 871.3 | 4.60 s | 94.6% |
| tool-4k | 170.2 | [169.2, 171.7] | 881.4 | 4.58 s | 99.4% |
| code-32k | 155.7 | [153.8, 156.7] | 2,123.7 | 14.54 s | 93.0% |
| prose-32k | 159.6 | [153.9, 161.1] | 2,078.2 | 14.52 s | 98.9% |
| tool-128k | 148.1 | [144.6, 148.8] | 2,674.4 | 47.48 s | 94.8% |

**Decode is dominated by cache warmth, not by context length.** The first pass over a prompt decodes 30–60% slower than every pass after it with time-to-first-token unchanged (code-4k: 112.5 cold against 164.0 warm), so round 1 is never pooled with the rest. Warm decode here is 148–170 where the recorded `bench.sh` figure is 104–109: two regimes of one engine, and only replay-against-replay in the same regime means anything.

**What the answer hash proves, and how far.** Inside one run it is a determinism proof: five samples of a cell that hash alike were decoded identically five times, which is exactly how `STRATA_HC_Q8` was shown not to be bit-identical below. Across runs it is weaker than it looks, and the weakness is upstream's rather than this harness's — greedy on this engine is not automatically reproducible, because the prefill MMQ path can settle the same prompt on different expert routes between passes, and with `STRATA_PREFILL_MMQ=0` it is bit-identical (Niko1221/Strata#2685, open: the same report as the greedy default, whose other half became a configuration here). Nothing in a results file records which of the two the engine was doing that day, so an answer hash that moves between two runs is a question about the image and its environment before it is a finding about the change being tested; the environment of both runs has to be named, as the recorded suites' does not, because `STRATA_PREFILL_MMQ` is not among the twelve variables the engine is told about.

**Sharp inside a run, soft between runs: about 1% within one run and about 2% from one run to the next.** The same four cells moved 161.1→164.0, 168.3→170.2, 156.0→155.7 and 146.7→148.1 across two runs, so a lever has to clear roughly 3% rather than 1% — and a bootstrap interval taken inside a single run cannot show that, which is why two runs per side are the unit of comparison.

**A third greedy run three days later says the engine is the engine.** `data/replay-results/greedy-20261017/` repeats the recorded suite on the image in service, after the overlay rebuild and a `sampling` block in the run config: 164.0→161.8, 170.2→164.2, 155.7→153.8, 159.6→157.4 and 148.1→140.6 -- between −1.2% and −5.1%, three of five outside the recorded bootstrap interval, mean about −2.5%. Two things matter in that table and neither is the speed. Every greedy answer hash came back **bit-identical** on all five cells, which is the result the request-level override is supposed to produce and the reason a model now serving at the card's preset still has a comparable greedy arm three days and one rebuilt overlay later -- and, against the MMQ caveat above, one observation in favour of this box being reproducible rather than proof of it. The drift itself is a few percent of decode on a box whose ambient load differs from 2026-10-14, within the band this page already allows between runs; a real lever still has to clear ~3%, and this run is why that threshold gets re-listened to rather than assumed.

**The floor is on the cold path.** Cold decode came back at 112.5 for code-4k and 100.7 for prose-32k, so the owner's 100 tok/s floor is met with about one token per second to spare exactly where a fresh session first meets the engine. That is the argument for taking the accuracy-positive `STRATA_HC_Q8` before any lever that only moves the warm median.

**Three guards the live box taught the harness.** Cells are sized from chars-per-token measured against the served tokenizer (code 3.836, prose 4.726, JSON 2.183 — a uniform guess built a cell named 128k that was 208,561 tokens and was refused as over context); every sample records whether `/slots` was already generating, and a run taken over foreign work exits as "not a baseline" rather than as a slow run, with `--require-quiet` making idleness a precondition so an unattended run either gets its baseline or says why it did not; and a cell whose median answer is under 60% of `--max-tokens` fails, because a task that stops at 35 tokens produces a full table of plausible numbers that measure nothing.

**The first lever measured came back negative, and the instrument is the only reason it was caught.** `STRATA_PREFILL_AUTO_MAX=16384` — inherited on a list of free wins — was deployed and measured twice against the recorded suite: 4K **+0.3%**, 16K **−5.5%**, 32K **−5.9%**, with run-to-run drift of 0.06–0.16%. It was reverted. The mechanism was already visible in the boot log: the ceiling was never the limit, `auto` took 9216 tokens either way, and the larger chunk borrows more expert-cache slots to hold its buffers (6,933 against 6,281). Fewer resident experts on a box reporting `pcie_frac 0.22` costs more than the re-streaming it saves, so anything that lends experts to the prompt path has to be weighed against the experts it evicts rather than the chunk it enables. Worth noting what the old resolution would have done with this: a 5% prefill change on an instrument that repeats within 0.2% is unambiguous, and the same change against the suite's ±6% decode spread would have been filed as noise and the flag left in place.

**The second lever was also a loss, and it was caught on an axis the suite does not measure at all.** `STRATA_HC_Q8=1` reads the hyper-connection projections from the GGUF's Q8_0 bytes. It booted on all four cards and came back at mean decode **+1.1%** — under the 3% the replay resolves between runs, and negative on two of five cells — against prefill **−8.2% to −15.5%** and first token **9–18% slower**. Q8_0 bytes are wider than the quantized ones they replace, so the prompt path pays for them on every token it reads, on the box that reports `pcie_frac 0.22`. Reverted. The decisive evidence was not the speed: the replay hashes greedy answers, and they changed (the code cell stopped at 156 tokens where the baseline ran to 256), so the flag is not bit-identical and its accuracy benefit is unproven rather than established. An unproven accuracy gain does not buy a 15% prefill loss; if accuracy is to be bought, it should be bought with a measurement of accuracy.

**What is and is not reachable from configuration on this engine.** The Strata engine's `environment` map carries twenty-one entries -- the thirteen it had (`--family`, `--quant`, `--kv`, `--kv-streaming`, `--vision`, `--vision-device`, `--gpus`, `--layer-split`, `--low-ram`, `--host`, `--port`, `--sampling`, `--tool-call-recovery`) plus `--conversation-cache-mib`, `--conversation-cache-min-free-mib`, `--conversation-cache-slots`, `--conversation-cache-min-tokens` and `--ple-gguf`, plus `--rope-scaling`, `--rope-scale` and `--yarn-orig-ctx` added on 2026-10-18 -- and nothing else. Eleven are settings the engine is told about on its own command line. One is a preset name this house's entry point reads and the engine never sees, one names a key the engine reads out of its run config but has no argument for, the five added on 2026-10-17 are arguments the engine does have but is not told about on the command line, and the three added on 2026-10-18 are the position ring a rope-scaled window is read through -- all of it: the entry point edits them into the argument list of the run config instead, because that is where the engine looks for them. All ten therefore reach the engine only as a line this house's entry point writes into that file, which is why an image without the entry point refuses a profile that states any of them rather than quietly ignoring it. Everything else the running command line shows (`--spec 4`, `--mtp`, `--max-context`, `--kv-resident`, `--resident-budget-gib`) is written by the image into `config/<quant>.json`. That file is not regenerated at every boot, which is what this page claimed until 2026-10-17: a normal start rewrites it from the file it just loaded, and a setup pass carries over every key it was not asked about -- `sampling` is named in that carry-over list -- so a hand edit survives the next start. That is worse than being erased, not better: it is invisible to the controller, it cannot be rendered from a profile, and it goes with the workspace, which is why all three facts above are written by the entry point on every start instead. That closes off the last argument that looked like a config change: `--pipeline-windows 2` passes all eight of its refusal conditions here -- `--serve`, four distinct stages, MTP drafter present with `--spec 4`, no `--batch`, no `--peer-device`, no helper caches, and `adapt_async` defaulting to 0 -- but there is no variable that reaches it, and `STRATA_PIPELINE_AUTO` cannot help, because on a non-HIP build the auto path assigns `on = false` unconditionally, so that variable can only ever turn the feature off. What was stated there as a plain consequence stopped being true the same day, and the reason it stopped is worth keeping straight, because it changes what "we cannot reach that" means from now on. Nothing in this house could write a key the engine reads out of its own run config, so run-config-only settings landed on the image side of the line. The entry point edits that file's argument list now, which moves `--conversation-cache-*`, `--ple-gguf`, `--adapt-async` and even `--pipeline-windows` to the reachable side -- a profile, a rebuild and a drain each, no new engine build. What replaced the barrier is worse rather than better: reachability is no longer the reason a lever sits unswitched, measurement is. `--pipeline-windows 2` still passes all eight of its refusal conditions and `adapt_async` still assigns `on = false` unconditionally on a non-HIP build, so that variable can only ever turn the feature off; `--adapt-async 1` answers differently from run to run, which would buy a drain for +6% nobody has measured on these cards. The two that survived that sorting are no longer rows in a table of ideas: they are configurations -- `...-full-route` and `...-cache`, each one variable from the configuration before it, each refused at render time if it cannot be honoured and one switch from being undone.

**What a request that sends no sampling used to get.** A request that names no sampling gets the backend's own default, and until 2026-10-17 the two backends this house has run disagreed about what that means. llama.cpp is started with `--temp 1.0 --top-p 0.95 --top-k 20 --min-p 0.0`, which is the Qwen3.8-Flash-Next card's thinking-mode set; Strata, given no `sampling` block in its run config, decodes greedy -- its own server says so ("An absent temperature keeps the engine's default, which is greedy") and its setup never writes the block. The router forwards an omitted temperature as omitted rather than inventing one, and this house's coding agent sends none, so every routed request to this model was decoded at the one setting the card does not recommend, and at the one that reproduces a verbatim repetition loop deterministically when the model falls into one.

**`--sampling` closes it, as a name and not as numbers.** The numbers live in `runtime/overlay/strata-vision-entrypoint.sh`, which writes the block into the run config on every start: `thinking` is the card's thinking-mode set (1.0 / 0.95 / 20 / min_p 0.0, no penalties), `instruct` is its non-thinking set (0.7 / 0.80 / 20 / 0.0 plus `presence_penalty` 1.5, which the engine does not apply inside batch windows), and `off` takes the block back out. Names rather than numbers because the engine refuses to start on a sampling value it does not understand -- a `SystemExit` at start, and for a model that owns every text card that is nothing serving -- so a value outside the table is refused when the profile renders, before any drain, and the boot that does run prints the numbers it wrote. Only an image carrying this house's entry point can be told a preset: the text-only Strata tags run upstream's entry point unchanged, and a profile that names `--sampling` on one of them is refused rather than ignored.

**It shipped as a second configuration, not as a change to the one in service.** On 2026-10-17 `flash-next-strata-solo` stated `--sampling off` and decoded the way it always had; `flash-next-strata-solo-thinking` stated `thinking` and decoded the way the card and the llama.cpp models do. They were the same image, the same shards, the same workspace, the same window and the same service IDs -- `AVariantIsOneLineApartFromItsOriginal` rendered both and refused the pair the moment anything but the sampling variable differed -- and the portal listed them apart by variant label, `greedy` and `card sampling`, because their display names are legitimately identical. The reason for the pair was that this model is exclusive and it is the thing the agents are typing to: a change to it is a drain the agent performs on itself, and the rollback of a change this cheap has to be cheaper than the change. Going over was an operator act at the portal and coming back was the same act in the other direction -- no checkout, no deploy, no edit, and nothing for the agent under it to survive. **The greedy arm was retired on 2026-10-18**, a day after it was measured: one sampling policy for the whole house is the position, the pair had served its purpose of making the move reversible, and a configuration nobody is testing costs a rendered launch, a chain step to keep honest and a row an operator reads as a decision. The preset is still stated rather than omitted: the run config lives in the workspace, which outlives both configurations, so a profile that names nothing would leave the thinking block sitting there being read by the greedy configuration that follows it. The pair shares that one workspace, which the provisioning invariant normally refuses, because same engine and same shards means the same pack -- a workspace of its own would buy a second copy of a tens-of-gigabytes pack and an hour of nothing serving on the first switch, for a directory that comes out identical.

**`tool_call_recovery` was the second switch, and it is the base configuration now.** This model sometimes writes a call to a declared tool in a form beside the template's -- `<parameter=NAME>` as the opener, JSON inside `<tool_call>`, a bare `<function=NAME>` at the start of a line outside code, or a second call inside the same wrapper -- and while the key is off the engine reads those four as prose, which for an agent is a turn that looks like it did something and did nothing. Upstream measures 92.9% of agent turns' tool calls read as intended with the key off against 98.3% with it on, over 1,462 turns of this model under a coding agent, and puts the calls its own parser dropped at 5.4% of turns. That is upstream's corpus, and it is no longer the only one: `scripts/transcript_loops.py --dropped` reads this house's own session store for the two things a dropped call cannot help leaving behind -- the call's markup in an assistant message that got no call, outside a code fence or a backtick span, and any step that ended in the parser's own `malformed tool call` error. Over 163 sessions and 16,702 turns that wanted a tool, every one of them served without the switch, the rate is **0.0%**: nothing arrived as prose carrying a call, and nothing died of the parse. The instrument is not blind -- the store does hold the markup, twice, quoted in a fence by an agent writing about this parser, and both occurrences went to the quoted column. So the 5.4% upstream found is not a tax this box was paying, and what this configuration buys here is insurance against a failure that has not occurred, exactly like the sampling step before it. So it ships exactly as the preset did -- `flash-next-strata-solo-thinking-recovery` states `--tool-call-recovery on`, sits one variable from `flash-next-strata-solo-thinking` under the same chain check, and is labelled `card sampling + call recovery` in the portal. It is a parser over the tools a request itself declared, run while the reply streams, so it costs nothing on the decode path and a request with no tools is unaffected; the failure it can add is a call where the model meant to quote one, guarded by the same fence-and-line logic that already guards the template's own form, and upstream found no instance of it. The image that carries it was built the same day, `16ffa1282a12…`, and until the revision that pins that id is deployed a container still runs the image before it, which ignores the variable exactly as the sampling image did before its own rebuild — so the first boot of this configuration is checked by its log line, not by the fact that the portal accepted the choice. (That id is now `local/strata:296b59d2f73c-vision-pre-cache`: the tag was rebuilt later the same day to carry the two switches below, and the id the engine entry pins is `761cafff21bc…`. Both switches are in one image, and the recovery switch is readable in that image's entry point, which is the only proof of it this house has. Rebuilding it is not `docker build` alone: the house layer has to re-declare `org.opencontainers.image.revision` with the source and trial labels, because Strata's own Dockerfile labels only the NVIDIA base and four paths -- the switch guard, the update cutover, the migration check, the recovery path -- read that revision back out of `docker image inspect`. The rebuild that forgot it built cleanly, was refused at the deploy gate as `pinned inference engine identity changed`, and cost the press of a button and nothing else, which is the shape this house prefers a mistake to take.)

**The next two steps were measures, and both have now been paid for.** `flash-next-strata-solo-thinking-recovery-full-route` -- retired on 2026-10-18 the day it was declined, with `STRATA_ROUTE_TAIL_SKIP=0` the only thing it existed to set; re-adding it is a profile file and one chain step, and the paragraphs below are the warning it would have carried -- set `STRATA_ROUTE_TAIL_SKIP=0` in the container environment -- an upstream variable, read with `getenv`, which is why it is the one of the two that needs no image rebuild and runs on the image already deployed. The hypothesis was that this box sits on the wrong side of the trade the skip makes: the engine drops a route it would have to miss, 96.1% of the missed expert entries in the trial were dropped that way, upstream prices the drop at KL 0.003--0.006, and upstream's own code turns the skip off when the expert cache runs near full because there it costs draft acceptance (70.1% to 68.2%) and 1--2% of decode instead. Measured on 2026-10-18 against the same configuration with the skip left at its default, it **does** drop what it says it drops and it is **not** measurably costing this box anything. With the skip on, 94.8% of route-tail misses since the start (91,811 of about 97,000) never reach the PCIe path and the engine's expert-cache windows report at most 284 reads; with `STRATA_ROUTE_TAIL_SKIP=0` the skip line is never printed at all and the same windows report 1,942 and 2,878 -- the mechanism, moving about sevenfold, confirmed from the engine rather than from the environment. And the speed axis it claims is the one axis this instrument cannot see: prefill came back the same to within 0.5% (4K, 16K and 32K prompt tok/s, three runs each), while two quiet bench runs of an *identical* configuration disagree by 10--30% on every decode-type number it produces, so neither upstream's +10--20% -- which its own help text prices for ``12-16 GB cards that miss experts``, on a model whose expert cache hits 97--99% -- nor the cost of taking the whole route is resolvable at the bench's sample size. So it is declined rather than disbelieved, which for this house is the same outcome as the 0.0% dropped-call rate and the same rollback: the default stays the default, the configuration stays selectable one switch away, and its `deployment_warnings` now carry the numbers instead of the hypothesis. What no instrument here weighed is the thing the flag actually trades against, the KL 0.003--0.006; a speed bench that cannot see an axis is not evidence that the axis does not matter.

`flash-next-strata-solo-thinking-recovery-cache` does need the rebuilt image, because the conversation cache reaches the engine as four keys in its run config and only this house's entry point can write them. It states a 16,384 MiB budget above a 12,288 MiB floor, two slots, and a 16,384-token minimum -- sized from this box's 6.3% of prompt time rather than from the 94% this page used to quote, with a floor placed above the 32.93 GiB page-locked expert complement rather than competing with it, and with the minimum keeping a short side request out of a slot holding a 126,614-token conversation. Measured the same night, and **selected**: it is what the model in service is running now. `scripts/strata_park_probe.py` drives three conversations of 76,620 to 92,688 tokens in rotation with 18-second gaps, so every one of them comes back to find its slot taken by the others. First sight of a conversation is 76,620 tokens read in 31.6 s. A turn that returns to a parked conversation is 87,302 tokens of context with 5,363 read in 6.4 s, and the engine's own log says so in the same breath: `conversation cache: restored 81939 tokens (checkpoint) in 135.2 ms`. That is **5.1x off a resumed turn**, bought by a park costing 200--820 ms and 1.7--2.6 GB, 6.46 GB in all across two parked conversations against the 16 GiB budget. Two slots served two of the three conversations and the third re-read its entire prefix (81,944 of 81,944, 81,973 of 81,973), which is precisely what a slot is worth and precisely how many of them buy: raising `--conversation-cache-slots` is a decision against `--conversation-cache-min-free-mib` and this box's RAM, not a default to move unmeasured, so the shipped configuration keeps the two slots it was measured with. `/metrics` is the running instrument -- `conversation_cache` `{"enabled": true, "budget_mib": 16384, "parks": 18, "restores": 9}` after the probe against `{"enabled": false, "budget_mib": 0, "restores": 0}` before it, with `bytes` never passing the budget -- and `off` remains one switch away.

**The benchmark could not have found any of that, and that is worth a paragraph of its own.** A benchmark run keeps the conversations it is measuring hot in a RAM slot, which is the one condition a conversation cache does not help; the same bench that is blind to the park shows prefill within 0.5% and an agent cache hit of 67.88 against 67.85, and would have reported the purchase as nothing. The measurement protocol that did work, in the order it mattered: one thing talks to the model at a time, because a single background conversation occupies one of six prompt-cache slots and evicts the run's own sessions -- the first baseline read 0.00% agent cache hit and 30,274 tokens re-read per session while the identical quiet run read 68.81% and 3; `prompt tok/s` and the agent cache hit are the engine's own statements and repeat to about 0.5%, while every metric that measures *time the request waited* moves by up to sixfold with unrelated traffic and is one-sided; and `scripts/strata_bench_compare.py` pairs the per-request samples and prints a bootstrap 95% CI with the word `invisible` when the interval spans 1.0, so a reader is not left to infer from a ratio of medians that something was measured. Use it for anything this bench has to decide.

**What it costs, and what it does not buy.** Measured upstream on this model with `--spec 4 --mtp`: draft acceptance 81.2% to 72.7% and decode 0.94x (CI 0.83-1.23) over 114 short requests, and about 76% to 72% acceptance with 62 to 59 tok/s on UD-IQ4_XS, this model's quant. Not accuracy: 26/30 against 25/30 exact answers and 15/15 against 15/15 valid tool calls in the same A/B, and zero repetition loops in either arm. What it buys is the card's own policy, one policy across the house, and the end of a failure mode that is deterministic when it does happen. `scripts/strata_replay.py --sampling thinking`, run against the thinking configuration, is the arm that prices it on these cards; it has been run, and what it came back with is below, because the first number it gave was wrong for a reason worth writing down.

**The sampled arm is measured, and it is cheaper than this suite can resolve.** 2026-10-17, both arms back to back on the image in service so the pair is same-day and same-cache: `data/replay-results/greedy-20261017/` as the control -- `temperature 0` in the request, five cells, six rounds, `--require-quiet 30 --retries 4`, exit 0 -- against `data/replay-results/sampling-thinking-20261017-clean/`, the same corpus at the thinking preset. Warm decode moved **−0.4%, +0.5%, −0.2%, −5.1%, −0.4%**: median −0.4%, four of five cells inside the control arm's own bootstrap interval, and the fifth (`prose-32k`) a point estimate whose sample spread covers the control's whole interval. Draft acceptance moved from 94.8% to 94.3% pooled, cell by cell 94.7→93.3, 95.9→95.9, 93.4→93.4, 98.6→99.2, 91.5→89.7. Neither arm repeated a line four times over.

**Why that number is a floor and not the price.** These cells enumerate strings copied out of their own prompt, so the next token is near-certain and sampling has almost nothing to choose -- the distribution is peaked, acceptance survives, and a token or two of difference in a 256-token answer is the whole mechanism available to cost anything. Upstream's 0.94x was taken over short mixed requests, where it showed up as acceptance 81.2% to 72.7%; acceptance here did not fall, so the corpus did not reproduce the condition that produces the cost. The honest statement is a bracket: what the thinking preset costs this box is between what this suite can see, about half a percent, and upstream's ~6%, and real agent turns are high-entropy enough to sit nearer the upper end than the cells are. The suite bounds the price; it does not settle it, and nothing in it says the switch was wrong -- a median half percent of decode is not a reason to keep a model off the model card's sampling.

**A first attempt at that run, an hour earlier, is the operational lesson.** `data/replay-results/sampling-thinking-2026-10-17/` exited 3 with eleven of thirty samples taken while the engine was already generating, and its −6.7% to −21.4% was a queue rather than a decode delta. The contamination was the session that started the run: an agent measuring its own engine is inside the thing it is measuring, so `--require-quiet` holds the *start* until the box is idle and cannot hold it idle. The clean pair above was taken in a gap in traffic with the driver saying nothing until both arms had returned. It also corrected one claim from the contaminated table, which is worth keeping because it is the kind of claim that survives if you do not re-measure: the two distinct `prose-32k` answers that "proved the preset was reaching the sampler" did not reproduce -- the clean sampled arm answered every cell identically five times, exactly as the greedy control did. That this corpus cannot tell the two arms apart textually is the same peaked-distribution fact as the decode result above, seen from the other side; the evidence that the preset is in force is the engine's own `/props` and boot line, not a replay.

**The loops themselves were looked for at home, and are not there.** `scripts/transcript_loops.py` reads this house's own DSH session store and counts runs of identical consecutive tool calls in the order the agents made them -- #1560's method -- with one addition, because the cheap version of that count lies in a specific direction here: a run counts as a stall only when the repeated call also *answered* identically. Over 157 sessions and 18,697 tool calls, all of it served greedily by this model, no session reached a run of 4, the longest run anywhere was 3, and every one of them was a `job_output(wait=true)` poll taken while a background job ran, which returns something new each time and is an agent waiting rather than an agent looping. So this box was not paying a repetition tax that the sampling change removes. What the thinking configuration buys here is the card's policy and one policy across the house, against a failure mode this store has not caught happening -- which is an argument for the switch being cheap rather than urgent, and the honest version of the sentence above about a deterministic failure mode. Nor is 18,697 calls proof of absence: the same scan against the sampled side needs days of traffic before it says anything at all.

**Two things do not move, and one of them is every number above.** A request that brings its own sampling still wins, and both of this house's instruments do: Bench Studio pins `temperature: 0` in every built-in profile and the replay sends `temperature: 0`, so every recorded measurement here is a greedy arm and stays one -- still comparable with itself, and no longer describing what production does. And going back to greedy is selecting `flash-next-strata-solo` again -- one drain, no edit and no deploy -- which takes the block out of the workspace instead of leaving it there for the next configuration, or a text-only image, to go on reading. Upstream has the same feature open as PR #1274 (`--thinking` / `--instruct` setup flags, opt-in, default path unchanged) as of 2026-10-17; when it merges, the table in the entry point goes and the profile states the engine's own flag. `reasoning_loop_recovery` stays off: it fired zero times in both arms of that A/B, and its `recover` mode additionally needs the xhigh effort sentence in the first system message.

**And the suite agrees with production, which is what makes it trustworthy and what corrected one of the levers above.** The suite's fresh 4K prompt measures 882.5 tok/s; production's fresh reads averaging 4,019 tokens measure 881 tok/s. Laying the two side by side, effective prefill throughput is strongly sublinear in the size of the read:

| Fresh read | 469 tok | 1,335 | 4,019 | 13,649 | 20,943 | 53,014 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Effective tok/s | 287 | 408 | 881 | 1,023 | 1,406 | 2,057 |

That is a 7× spread, and it is *not* a constant per-request cost — a fixed-cost-plus-rate fit over 229 fresh reads leaves 1.3 s of median residual and predicts the small buckets badly. What follows for the chunk cap is narrower than it first looked: reads below 8,192 tokens are a single chunk and the cap cannot touch them, so `--prefill auto:16384` is an experiment about the 13K–32K range only. **The lever that removes whole 25-second reads is not making prefill faster but not doing it: the conversation cache, which the engine leaves off by default.** It has now been measured on this box and selected -- `flash-next-strata-solo-thinking-recovery-cache` is the one in service, and `scripts/strata_park_probe.py` is what decided it: a 76,620-token conversation first costs 31.6 s of reading and returns later, through a parked checkpoint, as 5,363 tokens read in 6.4 s. The 6.3% of prompt time this page computed from the log is the share that is *eligible*; what an eligible conversation actually gives back when it comes back is the 5.1x above, and the two numbers answer different questions.

**The three questions the owner asked, closed against this evidence:**

1. **A 3-bit pack has no value here, and the reason is measurable rather than theoretical.** Hit rate 98.84%, zero file reads, 96.5% of the routed mass already resident: there is no memory-system pressure for a smaller pack to relieve. And the routed experts are the small part of a decode window — upstream's breakdown puts them at 4.2 ms of 34.3 ms, with the dense Q8_0 side "about 4.8 GB in every file" regardless of quant. Upstream's yardstick against Q8_0 (4,995 teacher-forced positions) puts `UD-IQ4_XS` at 88.91% same-top-token / KL 0.101, `IQ3_S` at 87.69% / 0.144 and `IQ3_XXS` at 84.46% / 0.202. 3-bit is a pure accuracy purchase of a non-bottleneck. The accuracy direction that *is* open is the other way: `UD-Q4_K_XL` at 93.09% / 0.056, for 16 GiB more experts.
2. **128K buys nothing.** The window costs RAM (2.2 GB of `k8v4` KV at 160K) and not decode; `--kv-resident 32768` is what bounds the VRAM and it does not move with the window, which is why the measured curve is flat. Dropping the advertised window to 128K saves about 0.5 GB of RAM and nothing else.
3. **The ceiling is 262,144, it was admissible, and it is what ships now.** The deployed router `c3a342b` carries `RESIDENT_CONTEXT_LIMIT = 262144` with the comment "256K window of the Qwen3.8 models. The runtime controller owns per-profile qualification", the model's native `context_length` is 262,144, and `ROUTER_CONTEXT_LIMIT` in `runtime/config.py` agrees. Above it needs YaRN scaling and leaves the contract. On the measured curve the window itself is worth ~1–2 tokens per second; **what bounds it is the tail, not the ceiling** — at 100–131K actual context p10 is already 98.1. The ladder below walked the window from 160K to that ceiling on 2026-10-18 and found the curve flat all the way to it. *Amended the same night:* after the factor ladder under **"Beyond the ladder"** measured what the rope carries past that edge, the contract moved -- LLM Router `0d9dc83` widened `RESIDENT_CONTEXT_LIMIT` to 524,288 and `ROUTER_CONTEXT_LIMIT` followed it in the same coordinated release, and the first rope-scaled window crossed on `flash-next-strata-solo-thinking-recovery-cache-yarn`. What shipping at that number took, and what the trial is watching, is **"The 2× rung, shipped as a trial"** below. *Amended again, for the Qwen4 pack:* the contract moved once more to 1,048,576 -- `RESIDENT_CONTEXT_LIMIT` in LLM Router and `ROUTER_CONTEXT_LIMIT` here, the router image shipped and pinned **before** the controller was allowed to publish at it, in that order and never the reverse, for the reason given under **"The 2× rung"** below. That number is the Qwen4-35B-A3B pack's own trained window rather than a stretch past one, so a profile at it states `--rope-scaling none` and none of the yarn machinery below is engaged; what a 1,048,576 session costs and holds on this box is a host-side measurement, recorded in `ops/reports/20261204-qwen4-35b-a3b/`, and not a claim this document makes.

**The levers, ranked by the headroom this machine actually shows.** All of them exist in the pinned 0.1.43 binary (checked with `--help` inside the running container) and none is enabled today:

| Change | Reach | Why it is here | What it costs |
| --- | --- | --- | --- |
| `--prefill auto:16384` / `auto:32768` (`STRATA_PREFILL_AUTO_MAX`) | profile env | only reads **above 8,192 tokens** are chunked, and those are the ones between 1,023 and 2,057 tok/s; the cap is 8,192 | borrows expert-cache slots (3.61 GiB already borrowed on CUDA0) |
| `--conversation-cache-mib N` | profile → run config | parked conversations are restored instead of re-prefilled; the engine's own default is `0`, off. This row said "94% of prompt time" until it was measured here at **6.3%** (above) | RAM, ~2.2 GB per parked 160K conversation, and this box wants its `--conversation-cache-min-free-mib` kept clear of the 32.93 GiB page-locked expert complement. **Shipped as a configuration**: budget 16384, floor 12288, 2 slots, 16384 minimum tokens |
| `--pipeline-windows 2` | workspace config | the split is 5/21/11/11 layers, so the 27.5 ms window is the **sum** of four stages whose slowest is ~10 ms; upstream +14–27% on a 4-stage AMD box | 160 MiB of expert cache per card; upstream measured it **flat** on 2× RTX 3090 NVIDIA, so it is an A/B and not a gift |
| `STRATA_ROUTE_TAIL_SKIP=0` | profile env | it is **on**, and it skipped **3,957,512 of 4,116,295 missed expert entries (96.1%)**: the trial is paying accuracy for speed right now, unmeasured | "4–10% decode" is upstream's number for a box that is not this one, and upstream itself switches the skip off when the expert cache runs near full because there it costs draft acceptance instead. This model runs `--resident-budget-gib 55` and gives back 88.3% of prompt tokens, which is the full-cache side of that trade. **Shipped as a configuration** (`...-full-route`) so the trade is measured rather than assumed; gate is mean decode against the recorded baseline, 3% clear of noise |
| `--ple-gguf P` (a wider n-gram table than the shard's own IQ4_NL) | profile → run config | the table is read off the SSD on the CPU path at tens of thousands of rows a second and never streamed to a card, so it is the one accuracy purchase on a `pcie_frac 0.22` box that does not go through the expert streaming that cost `STRATA_HC_Q8` its 15% | ~25.6 GB of disk and a declared mount. **Ships as capability only** -- every configuration states `off`: no table exists on this box, packing one needs the original 51.2 GB checkpoint, and the gate is a scored `--no-ple` ablation nobody has run yet. Worth knowing before anyone packs a table: setup.py forwards a stated `--ple-gguf` to the engine on its one- and two-shard paths, so a three-shard model honouring one has to be demonstrated on the box, not assumed from the flag's existence |
| `STRATA_HC_Q8=1` | profile env | the pack rounds the file's Q8_0 hyper-connection projections to BF16 and doubles their bytes; reading Q8_0 improves KL 0.0562 → 0.0526 and p99 0.925 → 0.716 | none known upstream ("opt-in until decided"); verify the byte count moves |
| `--adapt-async 1` | workspace config | +6% decode measured upstream on 2× RTX 3090, prefill unchanged | answers differ slightly run to run, identical within a run |
| `--expert-profile-save P`, then `--expert-profile P` | workspace config | the shipped `/opt/strata/data/expert-profile.bin` ranks all 24,576 experts generically; the adaptive tier has 11 hours of this owner's coding traffic to save | none; the profile goes stale as the work changes |
| `--max-context N` — the session window, which a profile states as `context_tokens` | profile → run config, on every boot | the one row here that buys **capacity** instead of speed: the ceiling was 262,144 and admissible the day this row was written (below), and it moved to 524,288 the same night with a rope statement attached. Until 2026-10-18 the number reached the engine only through setup.py's setup pass, which runs once per workspace, so widening a profile booted the window the workspace was born with and the switch refused the model for reporting a context other than the one it had promised | ~10.6 KB of streamed `k8v4` KV per token — 1.7 GiB at 160K, 2.8 GiB at 256K — out of host RAM and out of the park floor, while **VRAM does not move at all**, because `--kv-resident 32768` bounds it. Stepped and measured rung by rung in **"The session-size ladder"** below |
| engine `v0.1.43` → `v0.1.44.1` | new engine entry | "dense Q8_0 matrices read one row per block where that measured faster (RDNA4 and **sm_86**) … **the same bits as before**: decode +2.8 to +3.8%" — two of the four cards are sm_86 | new image entry and digests, a fresh provisioning receipt (it is keyed on image id, so it self-invalidates), a warm boot |

**Rejected before spending a drain on them, with the reason:** `q4_0` KV (+4% at 128K, perplexity +8–12% on long documents); 3-bit (above); `--batch 2` / `--batch-groups` (each conversation at ~55% speed, which breaks the floor outright); raising `--spec-min-p` (the house measured −16–24% decode for that change on llama.cpp, acceptance up and speed down); `--kv-resident` up (streaming already hits 97% at 129K, so the cells are not what is missing).

**How these are reached is a real constraint, not a detail.** `STRATA_*` variables and the already-mapped ones go in the profile's `container.environment` and are rendered by existing code with no new mechanism. `--prefill` is mapped in neither direction, and `--pipeline-windows`, `--adapt-async` and `--expert-profile*` have **no environment variable in the entrypoint at all**: they exist only inside `ai/strata-trial/data/config/strata-unsloth-ud-iq4_xs.json`, which is the engine's own state, is what the entrypoint starts from on every fresh container, and is invisible to the controller except through the slot window it reports. Ten statements do have a route now: this house's own entry point (`runtime/overlay/strata-vision-entrypoint.sh`, whose header states each fact it carries) writes the encoder's card, the sampling preset, the tool-call recovery switch, the conversation-cache budget, the PLE table, the session window and the position ring into that file on every boot, from the profile's environment — and, since 2026-10-20, the same entry point writes the three settings that reached this box as workspace hand edits: the per-card VRAM reserve, the control vector with its layer range, and the durable engine log path. `flash-next-strata-two-card-iq4-xs` is the first profile to use those three: what this configuration still carries inside its workspace, the probe declares in source, which is the day "an unstated fact leaves the file alone" stopped being a nicety of the overlay and became the reason a rebuilt image is safe under a configuration nobody intended to restart. `tests/test_provision.py` runs the real script against a stub workspace for each of them. `REINSTALL=1` regenerates that file from the environment and discards the edits that have no such route; the ones the entry point writes it re-asserts, which is what "the profile is the authority and not the file" means in practice. **A tuned argument that earns its place has to end up declared in the profile — the same way `--vram-reserve-mib` should have been — or it is one reinstall away from silently gone.** Each of them is a drain to apply: the warm boot now measures **115.3 s** and provisioning 1.6 s against a 3,600 s readiness bound, so an experiment is cheap, and the agreed circuit breaker (under 8 GiB MemAvailable, or under 150 MiB free on any of the four cards) still means switching back rather than debugging. One thing the route does *not* do is re-tune: setup.py's stored calibration is keyed on a hardware key that includes the context, so a *future* setup pass over a widened workspace spends its 15–30 minutes again.

**What is still unmeasured, and which instrument closes it.** Every number above is speed, and the trial has never been through Bench Studio — the 27B configurations each carry "a full Bench Studio coding session (2/2 passed)" while the trial carries a catalog warning that its output "has not been attested on this quant". Three instruments, at three prices, and they are not interchangeable:

- **`bench.sh` (`tools/strata_bench.py --long`)** — the speed gate, for prefill. Three minutes, attaches to the running server, needs no drain, repeats within ±0.6% on prompt throughput and time-to-first-token. **Its decode cells repeat only within about ±6%**, so they rank nothing that trades 4–10% of decode; run it silently and audit the window, because the session driving it is served by the engine it is measuring.
- **Bench Studio** — the only scored instrument on this machine, and the one that decides whether a change is *allowed*. It is not part of Strata and not a dependency of any speed experiment; it is needed for exactly one class of decision, the ones that buy speed with accuracy, of which route tail skip (96.1% of missed experts skipped, active right now, never measured here) is the only known instance.
- **Strata's own gates, both needing a GPU window rather than a measurement slot** — `bench/bench_vs_llama.py quality` generates the same two prompts from both engines at temperature 0 and writes them out **to be read by a human; it computes no score**, so it is a cheap greedy-output diff and no more. `tools/conversation_cache_parity.py` is the real thing — a full-model A/B/A parity gate over the engine's internal state — but it loads private engines sequentially and "requires an available GPU/model-loading window", i.e. a drain, and it is dry-run by default.

The order that follows is therefore set by what each decision needs: the speed-only levers go through `bench.sh` and cost nothing but a drain each; route tail skip waits for a scored run, because there is no honest way to price 4–10% of decode against an accuracy cost nobody has measured on this box.

## The session-size ladder (2026-10-18)

Widening the session is the one lever on this box that buys **capacity** rather than speed, and the question was how far it goes before it starts costing something. Four rungs, one deploy each, one number each: **163,840** as it stood, then **196,608**, **229,376**, **262,144**. Multiples of 16,384 rather than round numbers, because the pack's pages and prompt chunks are powers of two; the top rung is the number `ROUTER_CONTEXT_LIMIT`, the router's `RESIDENT_CONTEXT_LIMIT` and the model's native `context_length` already agree on, so the ladder ends where the contract ends rather than one rung short of it. A rung above this one is not a slower session, it is YaRN scaling and a different contract.

**What each rung is.** One line in the profile — `context_tokens` — and it moves **both** configurations of this model together, because the engine's run config is one file per workspace: two configurations of one model that disagreed about the window would turn a switch between them into a resize, 115 s of drain to change something the operator did not switch. The one-variable rule between them is what forces the pair to move as a unit, which is the rule working as intended. Everything else the rung touches is bookkeeping the house insists on: the two digests per configuration in `tests/fixtures/renamed-profiles.json`, re-pinned from the render rather than typed, and the launch catalog in `tests/test_controller.py`, whose `(192K)` label is computed from `context_tokens`. `git revert` and a normal update is the whole rollback: the same route rewrites `--max-context` back down.

**How each rung was measured.** `tools/strata_bench.py --long --clients 4 --quiet` against the running server (three fresh-prompt sizes, the agent session, four clients at once), then `scripts/strata_replay.py --cells code-4k,tool-4k --edge 0.95 --rounds 3 --warmup 1`: the two fixed cells are the ladder's control, since they are the same workload at every rung, and the edge cell sizes itself off `/health` — 95% of whatever window is loaded, 256 tokens left for the answer, and a name that states the width it came to (`edge-242k`), so the widest session on the box is priced by an instrument that can reach it. Then the facts of the boot: `/health.max_context`, `/slots.n_ctx`, the published catalog, MemAvailable, free VRAM per card, the KV and cache blocks of `/metrics`.

**The rule was: accept a rung if the sharp metrics' confidence intervals span 1.0, the window agrees across engine, slot and catalog, MemAvailable stays above 16 GiB, every card keeps 1 GiB, the conversation cache stays enabled, and the edge cell still decodes.** All three rungs passed, and the interesting part is how little moved.

| rung | 4K prompt tok/s | 16K | 32K | agent cache hit | agent decode tok/s | edge cell | edge decode (warm) | edge first token (cold) | expert complement | MemAvailable |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| **160K** (was) | 879 | 1,677 | 2,145 | 67.85% | 105.0 | `edge-151k` | 136.4 | 56.8 s¹ | 37,853 MiB | 67.5 GiB |
| **192K** | 875 (−0.5%) | 1,664 (−0.8%) | 2,124 (−1.0%) | 67.71% | 101.4 | `edge-182k` | 129.9 | 68.9 s | 37,761 MiB | 68.5 GiB |
| **224K** | 868 (−1.3%) | 1,660 (−1.0%) | 2,111 (−1.6%) | 67.80% | 104.8 | `edge-212k` | 131.9 | 81.3 s | 37,670 MiB | 65.7 GiB |
| **256K** (shipped) | 862 (−2.0%) | 1,653 (−1.4%) | 2,104 (−1.9%) | 67.83% | 98.5 | `edge-242k` | 132.0 | 91.5 s | 37,587 MiB | 64.7 GiB |

¹ The baseline's first pass of the 154,624-token corpus was the only genuinely cold one; by the time the clean baseline replay ran, the engine's own prompt cache already held it and the cold round read it in half a second. The three rungs above it each measured a width that had never been asked before, so their column is three honest first reads and one read from a slightly earlier attempt — the attempt whose two discarded samples were the 4K cells, not this one.

**Every one of those differences is inside what this instrument can see.** Read as ratios against the baseline, the sharp cells are 0.995/0.992/0.990 for 192K, 0.987/0.990/0.984 for 224K, 0.981/0.986/0.981 for 256K at 4K/16K/32K — intervals 0.3–1.4% wide, none of them moving more than 2%, and the agent cache hit which resolves 0.2–0.3% did not move at all (67.85 → 67.71 → 67.80 → 67.83). The decode cells, which repeat only within ±6%, are invisible at every rung exactly as the `--max-context` row in the levers table above predicted: **VRAM does not move with the window** — free VRAM per card read 1,727 MiB at 160K and 1,725 MiB at all three rungs, and the tightest card had 1,496 MiB free at the top rung — because `--kv-resident 32768` is what bounds it.

**What it does cost is RAM, and it is smaller than the arithmetic suggested.** 32,768 more tokens of window at ~10.6 KB of `k8v4` KV per token is ~348 MiB a rung; what actually moved out of the page-locked budget was the expert complement giving back 92, 91 and 83 MiB and the engine's arena growing 196, 190 and 187. The window is a ceiling on what a slot may grow to, not a reservation it makes at boot, which is why MemAvailable drifted 67.5 → 64.7 GiB across the whole ladder instead of falling by a gigabyte a rung. The park floor is what to watch instead: `--conversation-cache-min-free-mib 12288` and a 256K turn that parks are bidding for the same RAM, and that is the pairing this ladder leaves for whoever widens the *park*, not the window.

**At the edge the window is nearly free and completely predictable.** Cold prefill did not change with the window — 2,707 / 2,686 / 2,650 / 2,688 tok/s at 151K / 182K / 212K / 242K — so first token scales with prompt length and not with the size of the room around it: 56.8, 68.9, 81.3, 91.5 s, the same 2.7 K tok/s four times over. Warm, the whole conversation comes back from cache in 0.49–0.70 s at every rung and decodes at 136.4 / 129.9 / 131.9 / 132.0 tok/s, draft acceptance 89.6–94.6%. The weakest single edge sample anywhere in the ladder was 124.0 tok/s, against the acceptance rule's floor of 90 mean and 30 at p10. A 242K-token session on this box is a minute and a half once and two-thirds of a second thereafter.

**The measurement is the part that nearly lied.** The first baseline bench ran while the agent driving it was still talking, and recorded an agent cache hit of **0.0% against the clean run's 68.8%**, and 93.2 against 105.0 tok/s on agent turns — the house has one slot, and every request this session made evicted the conversation the suite was trying to keep. That folder is kept beside the clean one, labelled `CONTAMINATED-agent-was-talking-20261018T0407`, in `~/ops/reports/20261018-session-ladder/` along with every rung's bench, replay and facts JSON. The rule for a rung is therefore: start the whole run detached, then be silent — one command that launches bench and replay together and waits for both, no polling in between. The replay's own `--require-quiet` gate and its `CONTAMINATED` marks are what make a noisy run visible rather than merely wrong; two samples in the first 160K replay were flagged, discarded and retaken, and the run that reported `0` is the one quoted here.

**Adding a rung later** is one line per configuration, twice — `context_tokens` and the caveat sentence that states the capacity — plus the digests and the catalog label the same commit has to move, and `python3 -m unittest discover -s tests` says whether anything else was counting. What is *not* mechanical is that a rung is a drain and a warm boot: 115 s of warm boot against a 3,600 s readiness bound, and a switch that reads `/slots.n_ctx` against the promise before publishing, so a rung the engine cannot hold is restored rather than served. One thing the route still does not do is re-tune: setup.py's stored calibration is keyed on a hardware key that includes the context, so the first future setup pass over these workspaces spends its 15–30 minutes again, and no rung of this ladder ran one.

## Beyond the ladder: the YaRN probe (2026-10-18)

The ladder ends where the contract ends. The question it leaves is whether the next rung is reachable at all: `context_length` is 262,144, the pack carries no rope-scaling keys, so everything wider is extrapolation, and the engine's lever for it is `--rope-scaling yarn --rope-scale F --yarn-orig-ctx 262144`, fixed at startup because cached K is post-RoPE. The probe was two boots of one pack asked the same greedy questions, no profile and no contract touched: the run config's args edited on the host, one entry-point line so a wider `--max-context` survives fact 7, and `scripts/strata_replay.py --tail 20` moved the enumeration question into the **tail** of the prompt — 245,243 tokens in, the question at 245K, not at 3K — where position handling is the only thing that can answer it. The tail scorer (`answered_from`, `recall` of the enumerated tail items) ships with the tool.

**The boot itself is free.** 393,216 — exactly one factor of 1.5 — booted in 100 s, the same as the trained window, `/health` and `/slots` both stated 393,216, and the memory guard's budget was not close: the window is a ceiling on what a slot may grow to, not a reservation at boot, and 1.5× of 10.6 KB/token is a GiB the park floor does not notice.

**The tail did not degrade — it went the surprising way.** The same 245,243-token prompt at both windows was **bimodal at both**: tail-retrieval median 0.5 at the trained edge, 0.5 at the YaRN-scaled one, individual rounds near-perfect or near-empty, alternating with conversation-cache state, the near-empty rounds naming the right indices with invented verbs. Whatever that flakiness is, it is a property of the edge and the cache, not of the rope geometry. What the wide window then bought was the number nobody expected: the same question asked from **369,353 tokens — 1.41× the trained positions, deeper than the trained window can even be loaded — scored 0.95 and scored it identically in all five rounds**, one distinct answer, 124.8 tok/s decode, warm first token 0.95 s, cold 63.6 s, acceptance 92.3%. The trained edge, by contrast, answered 130–132 tok/s and *half*.

| boot | window | prompt | tail median | distinct answers | decode (warm) | first token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| trained edge | 262,144 | 245,243 | 0.5 | 3 of 4 | 130.2 | 0.68 s warm / 91.6 s cold |
| YaRN, same prompt | 393,216 | 245,243 | 0.5 | 3 of 4 | 131.6 | 0.68 s warm / 93.0 s cold |
| YaRN, deep beyond | 393,216 | 369,353 | **0.95** | **1 of 5** | 124.8 | 0.95 s warm / 63.6 s cold |

**One prompt family, and it is a probe, not a rung.** Both sides were measured with this session live — the replay's quiet gate flagged it (exit 1), which makes the head-to-head honest and the absolutes mildly pessimistic. A real rung beyond the contract is a source change — profile, catalog, digests, tests — and the demand tripwire (≈1% of turns above 256K; still 0 of 8,623, real max 174,545) says not before something needs it. The run also paid for itself in method: its first attempt appended flag values without their flags, the engine refused with `unknown argument: 393216` and crash-looped, and the auto-restore failed because it reached the config *through the container whose boot had failed* — the machine came minutes from needing a human. Every failure of that attempt is now a rule in the runner (host-side edits, structural verification of the args list before every boot, refusal watched in the engine log, host copies for every restore, `runtime apply` as last resort), and the second attempt ran end to end — break, measure, restore, verify — with nobody watching. Forensics, logs and facts: `~/ops/reports/20261018-yarn-ab/`.

**The factor ladder (same evening): how high does the rope go.** Three more geometries — YaRN at **2.0, 3.0 and 4.0** times, windows 524,288 / 786,432 / 1,048,576 — each booting from the contracted house, measuring, and restoring before the next was attempted. Each factor answers twice: a **control** at the byte-identical 245,243-token prompt (in-range quality is what a regular configuration lives on), and a **deep probe** at 0.95 of its own window — the top of what that geometry can load. All three booted in 100–110 s, the same as the trained window, and all three restored on their own; the box never left the contract for longer than a factor took to measure.

| YaRN factor | window | boot | control at 245K (in-range) | deep probe | deep tail (warm median) | deep decode | deep warm first | deep cold prefill |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1.5 (above) | 393,216 | 100 s | 0.5, bimodal | 369,353 | 0.95, 1 answer in 5 | 124.8 | 0.95 s | 5,804 tok/s |
| 2.0 | 524,288 | 100 s | 0.475, bimodal | 492,983 | 0.95, 1 answer in 5 | 119.5 | 1.22 s | 4,128 tok/s |
| 3.0 | 786,432 | 100 s | 0.95 | 741,460 | 0.85, 2 distinct | 111.0 | 1.79 s | 2,863 tok/s |
| 4.0 | 1,048,576 | 110 s | 0.95 | 990,703 | 0.775, 2 distinct | 105.2 | 2.36 s | 2,231 tok/s |

**There is no cliff, there is a slope, and it is not where the trained edge already is.** The in-range control never fell below what the trained window does at its own edge — the bimodal coin flip of the trained edge showed up at 1.5 and 2.0 and then, with n=4, went suspiciously clean at 3.0 and 4.0: small numbers, read it as "no in-range damage", not as "better than trained". The deep tail is where the rope shows its age: 0.95 identical answers at 2×, first wobble at 3× (0.85, two answer families, a cold round at 0.1), 0.775 at 4× with decode down to 105 — still over the acceptance floor of 90 — and cold prefill falling from 5.8 to 2.2 K tok/s as attention cost grows, which is what makes a million tokens a seven-minute first read. The practical edge this ladder draws on this evidence: **2× is as good as measured good gets, 3× works but stops being boring, 4× works but announces itself.** What would actually ship at any of these is still gated on the not-yet-measured list — bench battery and agent sessions at the geometry, the vision path, and whether the conversation-cache park keys entries by rope geometry — and on a demand tripwire sitting at 0 of 8,623.

**The 2× rung, shipped as a trial (same night).** The owner asked to run the 2× anyway, for a while, to see what it is like — which is the one gate above that a trial lifts rather than clears, so what shipped is a configuration that is honest about being one. `flash-next-strata-solo-thinking-recovery-cache-yarn`: one variable from its 256K sibling in both directions (`test_each_step_differs_in_one_variable_and_nowhere_else` runs the pair), `context_tokens` 524,288 stated with the ring it is read through — `--rope-scaling yarn --rope-scale 2.0 --yarn-orig-ctx 262144` — same pack, same engine, same everything else, the 256K configuration untouched and one switch away as the promised fallback. Four things had to be true for that one line to be honest, and each is now machinery rather than intention:

- **The contract moved first, in both repos, in order.** The router's `RESIDENT_CONTEXT_LIMIT` and `ROUTER_CONTEXT_LIMIT` went 262,144 → 524,288 together (LLM Router `0d9dc83`), and the router image shipped and was pinned **before** the controller was allowed to publish a 524,288 catalog — because the catalog is validated whole against that ceiling per request, an over-ceiling catalog is a 503 `INVALID_MODEL_CATALOG` on every model route while `/health` stays green, and the widening half of that hazard does not exist: a wide router serves the old 262,144 catalog without noticing. The router has no portal update button (only the controller does); its update is the manual sequence in its `docs/RELEASE.md`, run under `router-maintenance-begin/end` so the drain is announced.
- **A window above the trained one must state its ring, or the render refuses it.** `engine_rope_scaling` refuses an unknown ring word, a ring with no positive scale, yarn with no trained window named, a yarn window that does not exceed the trained one (the engine itself refuses that pair at startup), numbers stated beside `off`, and any of it on an image without the entry point. Capability scoring deliberately still saturates at 262,144 — a wider window buys no routing capability, only capacity.
- **Fact 8 strips on silence.** The entry point writes the three flags into the run config's args list when a profile states a ring — and takes them back out when it does not, which is the one place where this fact deliberately does not follow the conversation cache's "unstated leaves the file alone". The reason is the one verification the switch does not have: after a switch from the 512K profile to the 262K sibling, a surviving factor 2.0 still boots, still serves, still reports `n_ctx 262144` and passes the `slot context` check — a 262K window read through the wrong ring is wrong silently, so silence here means strip, and `test_a_stranger_s_ring_does_not_survive_the_switch_back` keeps that true. The overlay image was rebuilt the same way as every entry-point fact before it (same base, one layer, receipt `~/ops/reports/20261018-strata-vision-rope/`), pinned by id in `config/shared.json`, rollback tag `local/strata:296b59d2f73c-vision-pre-rope`.
- **The warnings say what is not yet known.** The bench battery and the vision path have not been run at this geometry; the conversation cache parked through the native ring and restored through the YaRN one is exactly the unmeasured interaction the ladder named, and the profile's own warning names where to look when a switch-back behaves oddly (`/metrics`, restores against re-reads). The demand that would make this the model in service rather than the trial — turns above 256K — stood at 0 of 8,623 the evening it shipped; the trial is the owner asking the question the log cannot ask.

Forensics of every measurement quoted above: `~/ops/reports/20261018-yarn-ab/`, and `scripts/strata_replay.py` / `scripts/strata_probe_factors.py` reproduce both probe shapes.

## Two cards instead of four: the two-card probe (2026-10-20)

`flash-next-strata-two-card-iq4-xs` runs the in-service model's own pack on the RTX 3090 and RTX 4080 SUPER and
loads `everyday` on the other pair. It is a probe, not a model worth a registry row of its own: it exists to answer
one question that four cards have been hiding, and the way back is selecting the configuration that was
serving, at the portal.

**The question is coverage, not speed.** The four-card layout is described above: `the caches hold 16571
of 24576 profiled pairs (~96.5% of the routed mass), best of 15180 placements`. A model that can hold
96.5 % of the routed mass has no memory-system pressure for a smaller pack to relieve, which is the
argument on the record against `IQ3_S` ([What the trial measured](#what-the-trial-measured-in-its-first-day-of-real-traffic-2026-10-14),
item 1). That argument is only valid while the coverage is real, and coverage is a function of the VRAM
the engine is allowed to page experts into — which is a function of the cards. Nobody has measured the
two-card side of that, and 96.6 GB of download is an expensive way to find out. So the probe changes the
cards and nothing else, and reads the same boot line.

**What it states.** `gpu_group: daytime` and no `exclusive`, so `--gpus 0,1` are the daytime pair and the
encoder moves to `CUDA2` — the third visible device, wherever the cards happen to end, which is the
placement change that let this configuration and the four-card one share one `host.json`
([Shared vision GPU](shared-vision.md)). `RESIDENT_BUDGET_GIB` 55 and `VRAM_RESERVE_MIB` 2048 — the two numbers the configuration in service
carries as hand edits inside its workspace, carried over rather than re-derived, and they are worth a
paragraph because re-deriving them is what went wrong first time. Both were sized from the cards: the pair
holds **40,952 MiB** (`nvidia-smi --query-gpu=index,name,memory.total` says 24,576 for the RTX 3090 and
16,376 for the RTX 4080 SUPER) against the in-service model's 69,616 MiB, so 55 GiB looked like 80.9 % of four
cards and became 32, and a per-card reserve of 2,048 MiB looked like 10.0 % of this pair instead of 5.0 %
of four and became 512. Measured on 2026-10-20 from that run's own log:

```text
strata generate: expert cache auto: 9.60 GiB free, 512 MiB reserved (+0 MiB for the draft head) -> 2806 slots
strata serve: 172 MiB of VRAM free with everything loaded - LOW: requests may stall; add --vram-reserve-mib 852
strata serve: CUDA1: 69 MiB of VRAM free with everything loaded - LOW: ... add --vram-reserve-later-mib 1211
strata generate: resident RAM mode: 32.00 GiB of experts in RAM (page-locked), 4057 in the GPU cache
strata serve: WARNING: 2671 of the 3270 borrowed slots have no RAM copy: their experts are streamed from the model file during every chunk
strata serve: file tier I/O this request: the OS read 44639.2 MB from storage (41262 major faults) for 26625.6 MB of expert reads
ggml-cuda (strata mmq): out of memory: cudaMalloc(&p, size)  in alloc at src/prefill/ggml_cuda_host.cu:127
```

So the reserve is not coverage. It is where prefill staging and window-graph capture are allocated, and the
~1,330 slots the arithmetic "gave back" were the room the first real request needed — at 512 MiB the engine
asked for 852 and 1,211 and then died in the allocation. And `--resident-budget-gib` is a ceiling on *RAM*,
which a smaller card set needs **more** of and not less: capped at 32 the pair put 2,671 of its 3,270
borrowed slots outside RAM and read 26.6 GB of experts from storage in 41,262 major faults, for a prefill
of 79.6 tok/s where the four-card model reads the file zero times. Two cards that cannot hold a request buy
nothing; that is the probe's first result, and it was found by a human noticing the daytime model was not
in VRAM (see [why nothing brought it back](#why-a-configuration-that-starts-serving-and-then-dies-is-the-one-gap-left)).
It is also a ceiling only the setup pass reads: an already-calibrated workspace keeps the placement it was
given, which is one of two reasons this configuration provisions into a workspace of its own. `CONTROL_VECTOR`/`CONTROL_VECTOR_LAYERS` carry the fitted
direction that 256K decoding depends on here, `STRATA_LOG` puts the engine log on the workspace instead
of in the container's stdout, and those three plus the reserve are the first instances of overlay facts
9-11 used in a profile: what the configuration in service still carries as hand edits, this one declares
in source ([the reachability note](#the-switch-prepares-the-trial-itself-and-what-the-measurements-still-do)).
The vector itself is an artifact — `llm/host-provided/refusal-direction-r.gguf`, 483,520 bytes,
`59f9ae8b4372107ae79044278a4406bdfe8f8861fe599aa5848515f0d072be38`, staged outside the workspace so a
checksum failure refuses the switch before anything is drained, and documented as the one
locally-built file in the model inventory. Its own workspace is `strata-pair-iq4xs/data`, never shared
with the in-service model's, so the probe can be re-provisioned without touching what is serving.

**Nothing else differs, and that is a test.** `test_the_two_card_probe_carries_the_resident_tuning_and_moves_only_its_cards`
compares the two rendered launches on a host with the shared encoder and refuses anything beyond the
cards, the five settings named above, and the vector mount: the sampling preset that defines the
greediness of a reply, the parked conversations and their floor, the recovery switch, the speculation,
the KV placement, the 262,144 window, the pack, the revision string, the capability profile. The
variables taken out are a named set rather than a discovered diff, so a tuning flag cannot escape the
comparison by being reclassified as a card. `nighttime` is answered by `everyday` at its own
98,304 while `daytime` stays at 262,144 — the two session lengths the trial is run at, asserted off the
published contract.

**Running it.** `python3 -m runtime gate --profile flash-next-strata-two-card-iq4-xs` refuses before
anything moves if the artifacts or the engine identity are wrong; `provision` builds the workspace while
the model in service is still serving, because provisioning happens before the drain; `apply` (or the portal, or
`POST /api/profile-switch`) drains, starts, verifies, and publishes. The forward drain refuses rather
than interrupting a generation, so an 800-second tail question holds the switch open rather than being
cut — `Drain timed out; no active generation was stopped`. The first boot reads its own run config back:
`expert cache auto`, the placement line, `resident RAM`, and the `0 blob reads from the file` line that
says the shards were mapped and not re-read.

**The readings that decide it, all of them from the engine's own log** (`/data/strata-engine.log` on the
probe's workspace, which is why `STRATA_LOG` is declared):

The four-card column is not folklore. Read on 2026-10-20 at 05:09 UTC, from the boot the deploy of this
revision gave the configuration in service, with
`grep -a -E 'caches hold|predicted|expert cache auto|resident RAM|blob reads' <workspace>/strata-engine.log`:

```text
strata generate: expert cache auto: 6.75 GiB free, 2048 MiB reserved (+0 MiB for the draft head) -> 1464 slots
strata generate: layer split auto: K=5,26,37 - predicted 27.8 ms per decode window; the caches hold
  16452 of 24576 profiled pairs (~96.3% of the routed mass), best of 15180 placements
strata serve: resident RAM: 33.48 GiB of experts in RAM, 2132 exchanged with the VRAM tier, 0 blob reads from the file
strata serve: decode expert cache hit rate: 98.8% (347815 hits / 351973 lookups)
```

That is the reference the two-card arms are compared against, and it cross-checks the arithmetic above:
the same `fprintf` computes `slots = (free − reserve) / max_blob`, so at that moment a cached expert
cost 3.32 MiB of the card's free memory — an upper bound on the 2.31 MiB figure, because the reserve term
in the engine also carries the prefill window and the draft head (`src/program/generate.cpp`, the
`expert cache auto` line). Read the arm's own line rather than trusting either constant.

| Reading | Four-card, recorded | Two-card, what it has to show |
| --- | --- | --- |
| `the caches hold N of 24576 profiled pairs (~x % of the routed mass)` | 16,295 – 16,571 pairs, ~96.5 % | the whole point; `IQ3_S` is a coverage purchase only if two cards cost 15 % or more of that count |
| `predicted N ms per decode window` | 27.5 – 27.8 ms | up, and how far is the decode story |
| decode p10, requests at 131K and above | 82.3 tok/s (171 requests, median 95.3, median context 163,979) | the gate: at or above the box's own tail, not the trial table's 110 |
| `resident RAM: N GiB` | 33.48 GiB | shared with `everyday` for the first time; MemAvailable is the breaker |
| answer hash, `scripts/strata_replay.py` | the fixed corpus | unchanged. Bench-pooled decode medians carry a ±6 % interval and every lever here trades 4-15 %, so the replay is the measurement and the tok/s figure is the smoke |

**Breakers, agreed before the run:** MemAvailable under 8 GiB, or under 150 MiB free on any card, and
the probe goes back to the configuration that was serving rather than being debugged in service. The
262,144 window costs RAM and not decode — about 3.5 GiB of k8v4 at full width — and 44 GiB is a ceiling
the engine was asked not to exceed, not an allocation it makes, so the resident RAM line is read and not
predicted.

**Two things this box cannot see from inside the configuration.** Both text pairs straddle both PEX8747
uplinks — the RTX 3090 under root `64:00.0`, the RTX 4080 SUPER under `16:00.0`, and the Everyday pair
across the same two — so this is the first configuration whose expert cache misses compete with another
engine's reads, and `pcie_frac 0.22` is a single-stream probe that structurally cannot see the
contention. And power is unassessed rather than safe: 1,205 W of card limits with no wall meter. The
RTX 3080 that carries the encoder for whichever configuration is selected is running at 2.5 GT/s ×4
against its 16.0 GT/s ×16, so picture work is slower than the hardware is capable of; no text tensor or
draft touches that card.

Both arms are run, whichever way the probe reads: two cards, then the 3-bit pack on the same two cards.
A probe that looks fine and a quant that then moves the coverage line are both results, and the one
outcome that teaches nothing is a quant skipped because the probe "obviously" had to be fine.

### What the pair actually measured (2026-10-20)

Carrying the two numbers over instead of re-deriving them is the whole difference between a trial and an
accident. Booted at 07:27 UTC with `--vram-reserve-mib 2048 --resident-budget-gib 55` on the RTX 3090 and
the RTX 4080 SUPER, the pair reads:

```text
strata generate: expert cache auto: 9.60 GiB free, 2048 MiB reserved (+0 MiB for the draft head) -> 2345 slots
strata generate: resident RAM mode: 41.01 GiB of experts in RAM (page-locked), 3393 in the GPU cache
strata serve: 1688 MiB of VRAM free with everything loaded
strata serve: CUDA1: 1587 MiB of VRAM free with everything loaded
strata serve: resident RAM: 41.01 GiB of experts in RAM, 52492 exchanged with the VRAM tier, 0 blob reads from the file
strata serve: decode expert cache hit rate: 87.4% (195972 hits / 224181 lookups)
```

No request died, nothing read the file, and both cards kept a metre and a half of VRAM in hand. The
resident budget, given its own value instead of a fraction of the cards, took **41.01 GiB** -- more than
the 32 GiB the arithmetic had called for and more than the four-card layout's 33.48 GiB, which is exactly
what a smaller card set needs: the experts the GPUs cannot hold have to be somewhere, and RAM is the only
somewhere the engine can page-lock.

The coverage line is the result the probe was built to read, and it is surprising:

| layout | cached pairs of 24,576 | share of routed mass | placement search |
| --- | --- | --- | --- |
| four cards (in service) | 16,452 | ~96.3 % | best of 15,180 placements |
| two cards | **9,795** | **~96.9 %** | best of 46 placements |

The pair caches **40.5 % fewer** expert pairs and still covers more of the routed mass, because rank
order is steep -- the heaviest pairs arrive first, and the two-card layout simply stops earlier down the
same curve. So both halves of the 3-bit rule fire at once, and the honest reading is the one that was
written down as the abort line: at 96.9 % of the routed mass `IQ3_S` is **not earned**, even though the
expert *count* fell four times as far as the trigger set for buying it. Count is the wrong unit for this
purchase and mass is the right one. The caveat, kept where it can be seen: the pair's placement search
examined 46 candidates where the four-card layout examined 15,180, and the engine itself warns that with
mismatched cards the prediction `may not rank them` -- so 96.9 % is what the search believes, not what a
user feels. What a user feels is [the replay](#what-the-trial-measured-in-its-first-day-of-real-traffic-2026-10-14).

One more thing this trial found, because it cost three hours and belongs to whoever comes next: turns
began failing with `EMPTY_UPSTREAM_RESPONSE` -- reasoning streamed, then `finish_reason: stop`, no
answer -- at prompt sizes from 140 tokens to 170,598, on both configurations, and on the day before the
trial as well. Every software explanation was wrong. The machine had the answer:

```text
NVRM: Xid (PCI:0000:1a:00): 31, pid=3013814, name=strata: MMU Fault: ENGINE GRAPHICS GPC6 ...
RTX 4080 SUPER   enforced.power.limit 255.00 W   of power.default_limit 320.00 W
```

A GPU MMU page fault inside the inference process, on a card running 20 % below its default power limit.
`journalctl -k -b | grep -i xid` is readable here without sudo and should be the first thing read when
the model starts producing strange turns, before any amount of reasoning about prompts and parsers.

### Why a configuration that starts serving and then dies is the one gap left

The probe was switched to at 06:11 UTC on 2026-10-20 and the switch **succeeded**: `apply` drained,
started both models of the probe's configuration, waited for the engine to be healthy *with its model loaded*, published it, and
returned `changed_services: ["qwen3.8-flash-next-ud-iq4_xs", "qwen3.8-27b-abliterated-q6_k"]` — every model the target names, in the order the configuration names them, which is what a switch to a different configuration means. The engine then answered its own verification request —
57 tokens, 6 tokens generated, 67.5 tok/s — and died on the next thing a real user sent it:

```text
strata serve: WARNING: only 172 MiB of VRAM free at the start of this request (below 512 MiB)
ggml-cuda (strata mmq): out of memory: cudaMalloc(&p, size)  in alloc at .../ggml_cuda_host.cu:127
```

Nothing in the runtime disagreed, because nothing was looking. Restoration — the machine's own way back to
the configuration that works — is armed in exactly two places, and both of them are inside a transaction
that is failing: `schedule_restoration()` is called when a switch raises and when a recovery raises. A
transaction that completed is closed, `active.json` says so, and a backend that publishes, passes its own
health and residency checks, and then kills itself on the first request it is actually given is a
*successful* switch that stopped being true. `docker` restarted the container under
`restart: unless-stopped`, and each reboot took 115 s and ended the same way, because the request that
killed it was simply the next request.

Daytime was unserved from 06:12:54 (the engine's last line) until a human used the lever at 06:17:24 —
transaction `ffbe471f`, back on `flash-next-strata-solo-thinking-recovery-cache` at 06:19:31. The
plan this configuration was written against promised that a bad new configuration would go back to the
working one by itself, and it did not, for this one reason: the promise was implemented as "a switch that
fails", and the failure was a switch that succeeded.

The shape of the fix is small and the tests for it belong in `tests/test_restoration.py` with the rest of
them: a switch that publishes a self-provisioning engine should keep watching that engine for a while, and
a backend container that exits inside that window should arm the same restoration a failed switch arms,
with the same backoff and the same rule that the host is never left drained with nobody serving. Until it
exists, the honest statement is that a two-card experiment can be *switched* unattended and cannot yet be
*survived* unattended, and that the memory headroom of the thing being switched to is the reason you would
want it.

### The 3-bit arm: `flash-next-strata-two-card-iq3-s`

One variable from the probe: the pack. ISTA-DASLab's GSQ-RCO `IQ3_S` at revision
`ed59f92082b1e93c0e96d60a8b11aab089b52f09` — the same revision this box already mounts this model's
encoder projector from, so the arm adds two files and no new source:

| Shard | Bytes | sha256 |
| --- | --- | --- |
| `Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00001-of-00002.gguf` | 54,817,524,224 | `4c1eb2ceb4915e1192f4f386021897bde56a97f40a0bb78bb86465e0f7d2aca3` |
| `Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00002-of-00002.gguf` | 28,800,138,432 | `316b46f3a2dbd68c900f43136ab9449f9dcc3725dfd8c794847c204bc161e113` |

Those two hashes are Hugging Face's own LFS oids, read from
`https://huggingface.co/api/models/ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF/tree/main/IQ3_S`, so what
the fetch verifies against is what the publisher published and not a transcription. 83,617,662,656 bytes
total — 77.9 GiB, which is also setup.py's own `download_gb: 83.6` for the tier, arriving on a host with
496 GB free at 45 % used, so it lands at about 50 %.

**Measured, and it overturned the rule written for it.** Same afternoon, same corpus, same harness, engine
quiet, five warm rounds; the reference is the four-card configuration re-measured after the power
correction (`### What the pair actually measured` above explains why the morning reference had to be
repeated):

| cell | 4 cards, 4-bit — in service | 2 cards, 4-bit | **2 cards, 3.5-bit — this arm** |
| --- | --- | --- | --- |
| code-4k | 159.4 | 98.8 | 148.5 |
| tool-4k | 161.1 | 119.8 | **175.1** |
| code-32k | 151.7 | 113.1 | **158.9** |
| prose-32k | 152.1 | 85.4 | 128.4 |
| tool-128k | 141.2 | 91.1 | 138.5 |
| edge-158k | 137.7 | 118.1 | **150.6** [146.5, 151.3] |

Both two-card arms clear the agreed floor — the four-card box's own measured `p10 82.3 tok/s` in the 131K+
bucket — and the 3.5-bit arm does something nobody predicted: **it beats the four-card model** at the
bucket where this box's traffic actually lives, by 9.4 %, on half the cards, and at three of the six cells
outright. Its own boot says why:

```text
strata generate: native pack: /data/packs/iq3_s experts (largest blob 2.66 MB)
strata generate: expert cache auto: 11.06 GiB free, 2048 MiB reserved (+0 MiB for the draft head) -> 3654 slots
strata generate: layer split auto: K=27 - predicted 23.7 ms per decode window; the caches hold 13034 of 24576
  profiled pairs (~97.9% of the routed mass), best of 46 placements
strata serve: decode expert cache hit rate: 81.5% ... 2.5% of all 129477 routed
```

Smaller experts mean 3,654 cached slots where the 4-bit pack fitted 2,345 on the same two cards, and
**97.9 % of the routed mass** where the four-card 4-bit layout holds 96.3 %. The hit rate is *lower* than
the 4-bit pair's (81.5 % against 87.4 %) and the arm is still faster, because a miss is cheaper than the
slot it saved: fewer bytes per expert over the same PCIe links.

The rule this arm was gated on said: buy the smaller pack if the two-card layout's cached-expert count
falls 15 % or more below the four-card 16,452, and do not buy it if the layout already holds 94.0 % or
more of the routed mass. On the probe the pair held 9,795 pairs (40 % down, so *buy*) at 96.9 % of the
mass (so *do not buy*), and the abort line won — which the measurement now shows was the wrong
conclusion, reached because the rule priced coverage and the box pays in decode. So the rule is recorded
as falsified rather than as satisfied: coverage mass was never the thing being bought. What the arm
actually costs is upstream's own 1.2 points of measured agreement against the reference quant, and a
different recipe (ISTA-DASLab's GSQ-RCO rather than Unsloth's UD) rather than the same weights at fewer
bits; the greedy answers on this corpus came back identical to the four-card model on five of six
cells, the sixth being the cell that differs between two runs of the four-card configuration itself.
Which of those two columns a person values is an owner decision, and this is the measurement to make it
on rather than the coverage line that was written before it.

The pack reaches the engine as two words, not a path: `--quant IQ3_S` becomes `MODEL=IQ3_S` and
`--family qwen` becomes `FAMILY=qwen`, and the entry point assembles the filenames from the family table
with `GGUF_DIR=/weights`. The profile's `--model` path is the primary shard, and it reaches the launch
only as a mount and as `catalog.model_path` — which is why the artifact list, not the argument, is what
has to be right.

`test_the_two_card_quant_arm_is_the_probe_with_its_pack_swapped` is the guarantee: the two arms' rendered
launches are compared and may differ only in the pack they name, the shards they mount, the workspace
each owns, and the contract keys that echo a pack (`model`, `default_model`, `model_path`,
`quantization`, `revision`, the capability name). The cards, the reserve, the resident budget, the window,
the sampling preset, the parked conversations, the recovery switch, the speculation, the control vector
and the second model are held identical by that test rather than by the fact that both profiles
were generated from one another.

**What the arm trades, upstream's own numbers:** against Q8_0 over 4,995 teacher-forced positions,
`UD-IQ4_XS` is 88.91 % same-top-token at KL 0.101 and `IQ3_S` is 87.69 % at 0.144 — 10.7 GB less weight
for 1.2 points of agreement. And `setup.py` prices `IQ3_S` at `ram_gb: 62` against `UD-IQ4_XS`'s 48, with
an arena of 50.3 against 59.5, describing it as needing "a 64 GB PC with little else running". The
direction of that RAM figure is the opposite of what a smaller pack suggests, and this is the host where
two engines loaded at once: 123.2 GiB total, 61.8 GiB MemAvailable when this was written. MemAvailable
under 8 GiB and the arm goes back, same as every breaker here.

**The abort line, agreed before the run:** if the 3-bit boot still reports **94.0 % or more** of the
routed mass with a cached-expert count less than **15 % below** the probe's, the coverage argument this
arm exists to test has not been made, and the 78 GiB is released rather than kept as an experiment nobody
finished. Both readings come from the same boot lines described above, and both arms are run whichever way
the probe reads: a probe that looks fine and a quant that then moves the coverage line are both results,
and the one outcome that teaches nothing is a quant skipped because the probe "obviously" had to be fine.

## The Qwen4-35B-A3B engine line (strata-q4-e654c31512de)

The Qwen4-35B-A3B pack (family `qwen4-35b-a3b`, arch `qwen4exp_q4_lite`) is served by the
`q4_lite` shape of the Strata engine and not by the Flash-Next line above: the image carries the
generic 0.1.73 engine under `components/engine/` and, under `components/shapes/q4_lite/`, the
same engine program compiled with `-DSTRATA_GEOMETRY=q4_lite`, and the terminal selects the shape
by the model's family, so `components/engine/` still holds exactly one directory. This line was
recorded only in `ops/reports/` until this entry indexed it; the deployment record for the move
below is `ops/reports/20261207-strata-0.2.28-upgrade/RECEIPT.md`, and the Qwen4-35B-A3B
deployment that preceded it is `ops/reports/20261204-qwen4-35b-a3b/`.

- **Engine `strata-q4-e654c31512de`** (line in service, 2026-12-07): Strata `v0.2.28` at
  `e654c31512de7dce66cd767c210ffb28d8e26fb9`, the commit the `v0.2.28` tag object points at,
  image `local/strata:0.2.28-cuda13-runtime` (`14b7d706…`), built on the host that runs the model
  over the immutable `ghcr.io/niko1221/strata:0.2.28-cuda13` base (manifest/repo digest
  `f39099f5…` -- the same semantics the 0.2.27 entry's base digest carries, and not the OCI
  config digest; `latest-cuda13` resolves to it, so 0.2.28 is the current CUDA line). The
  deployment adapter is the house overlay reused verbatim -- byte-identical to the 0.2.27 line,
  entry point sha256 `86484b4a…` -- so the `reasoning_close_retry` receipt is the same receipt,
  and the controller's pinned-identity gate is satisfied by the adapter's own hash and the
  image's `revision` label rather than by the per-build id.
- **What 0.1.75.1 carries.** The shape component is `strata-q4-lite` **0.1.75.1** (build_id
  `release-0.1.75.1-cuda13-13.0`, `min_driver.nvidia 580.65`, archs sm_75/86/89/120), which is
  what loads the Qwen4 GGUF. The Unsloth ladder grows from three names to six -- UD-Q4_K_XL,
  UD-IQ4_XS, UD-IQ3_XXS, UD-Q5_K_XL, UD-Q6_K_XL, UD-Q8_K_XL -- and `ENGINE_FEATURE_MIN` gates
  `parallel`, `ram_reserve`, `context_1m` and **vision** at 0.1.75: the standalone q4-lite reads
  pictures via `--vision Vision.strata`, and the upstream 0.2.27 record that the Qwen4 UD GGUF
  builds stop at load with the picture reader enabled is superseded -- on 2026-12-07 both live
  profiles booted with the reader on against the 0.1.75.1 shape and answered image prompts on
  the shared 3060 Ti on the direct and the router path alike. The projector requirement is
  unchanged: `mmproj-BF16.gguf` must be mounted beside the shards as a profile artifact, because
  `setup.py` looks for it in `GGUF_DIR` before Hugging Face. The derived artifacts (the 40-block
  trunk view, the expert pack, the MTP runtime drafter) were produced under 0.1.74 and load
  unchanged under 0.1.75.1. Native context reaches 1,048,576 on the `.strata` tiers;
  `CONTEXTS_STRATA` still caps the GGUF ladder at 524,288, and both live profiles stay at
  262,144 / 524,288. The higher quants are an engine-level admission, not a fit: the VRAM fit
  for UD-Q5/Q6/Q8 on the 3090+4080 pair needs separate measurement before the operator acts on
  it.
- **Migration, and the retention window it leaves.**

| Change | Reach | Why it is here | What it costs |
| --- | --- | --- | --- |
| engine `strata-q4-117c554a849e` → `strata-q4-e654c31512de` | new engine entry | strata-q4-lite 0.1.74 → 0.1.75.1 on the same generic 0.1.73 engine and the same adapter bytes: the picture reader's stop-at-load record is superseded and the quant ladder grows from three names to six | new image entry and digests, a fresh provisioning receipt (keyed on image id, so it self-invalidates), a warm boot |

  The 0.2.27 entry `strata-q4-117c554a849e` is **not replaced**: it stays registered as the
  rollback target until the 0.2.28 entry has completed one full switch cycle including a
  rehearsed rollback -- done 2026-12-07 -- and **no later than 2026-12-21** (14 days after both
  profiles are re-pinned and verified). Then the 0.2.27 registry row goes and
  `local/strata:0.2.27-cuda13-runtime` (id `9173e4028e1b`; the alias tag `…-q4a` points at the
  same id) is removed **by name**, never by a blanket prune. The new tag is referenced only by
  the new registry row and the two Qwen4 profiles. Until the row is deployed the controller
  reports report-only drift (`ready: false`, `differences: ["image"]`) and nothing auto-reverts;
  a controller `apply` before deployment would render 0.2.27, which is why the profile re-pin
  waits for it.

### Require a resident Strata n-gram table

A Linux Strata profile with a standalone table can set `"require_ple_ram": true`.
Point `--ple-gguf` at a declared read-only artifact and set the container's
`ulimits.memlock` to `-1`. Keep the original host file intact when changing precision.
For a two-shard model, the second mount can retain its required split filename while
its source, byte count and SHA-256 identify a different, compatible PLE table.

The controller sets `STRATA_PLE_AUTO_RAM=1` for that service. Strata decides whether
it can lock the table. Before publishing the catalog, the controller runs a Python 3
probe inside the backend. It matches the serving process's `--ple-gguf` and the mounted
file's device and inode in Linux `smaps`. It requires a locked mapping from offset
zero covering the entire file, sufficient `VmLck`, and every page resident according
to `mincore`. A process's RSS alone can undercount resident file pages. This check
assumes a standalone table in one mapping.

A failed check during a switch triggers the usual restoration of the previous release.
The check runs at publication, including republication. It does not poll a running
process between publications. Omit the field to retain the existing behavior.

For a RAM copy independent of the disk cache, add `"ple_tmpfs": true` alongside
`require_ple_ram`. Set matching positive `container.mem_limit` and
`container.memswap_limit` values with enough room for the table and the full model.
This disables swap for this container only. The Linux cgroup v2 startup check
refuses to copy unless the swap limit is zero and `/weights` is a tmpfs.

The container copies the read-only source from `/run/ai-runtime-ple.gguf` to the
original table path under `/weights` before starting Strata. Other artifacts remain
read-only bind mounts. Budget one read of the table per launch. The RAM copy
disappears when the container stops. The publication checks still apply.

## Speculative decoding experiments



These follow the DFlash 2 review of 2026-10-07, and they are records: the measurements and the names in them are what this house used on that date, when the coding resident was called Daytime and the everyday resident Nighttime, and the configuration ids below were retired or renamed on 2026-10-15. DFlash 2 drafts a block of tokens per pass from a small model trained for Qwen3.8-27B. llama.cpp supports it ([#27342](https://github.com/ggml-org/llama.cpp/pull/27342)), and both pinned engines include it. With `--split-mode tensor`, however, it aborts in `ggml-backend-meta.cpp` ([#28777](https://github.com/ggml-org/llama.cpp/issues/28777), [#27833](https://github.com/ggml-org/llama.cpp/issues/27833)); the fix [#27858](https://github.com/ggml-org/llama.cpp/pull/27858) is an unmerged draft. Each experiment is one configuration that adds one drafter to the configuration it names, and each has its own alias for separate benchmark history. The owner benchmarks each one; the runtime only verifies that it loads and drafts.

1. **Copy drafter:** `qwen27b-q6k-copy-drafter-with-nighttime` and `flash-next-solo-128k-copy-drafter`. Retired on 2026-10-07 after the owner's planning session.
   - **Change:** `--spec-type draft-mtp,ngram-map-k4v`. llama.cpp tries the lookup drafters before draft models. When the last 12 tokens recur in the context (`--spec-ngram-map-k4v-size-n`, default 12), `ngram-map-k4v` proposes up to 48 copied tokens (`size-m`, default 48); otherwise MTP drafts its usual three. It needs no VRAM.
   - **Expected:** a published DFlash 2 study measured +68% on iterative multi-turn coding from one lookup drafter, and nothing on single fresh prompts. A long rejected lookup draft costs a larger verification batch, which matters more for the Flash-Next MoE than for the dense 27B.
   - **Engine:** the 27B configuration is on `836d571`, which predates #29924. That fix concerns lookup drafts truncated at temperature > 0, which happens only at the end of the context window.
   - **Result:**
     - **File rewrites (quick check):** 2.4× on 27B (270 against 111 tokens per second) and 1.9× on Flash-Next.
     - **Planning:** slower. Over the owner's 26-request planning session it averaged 55.4 tokens per second, with 42% of drafted tokens accepted, at contexts up to 53K.
     - **Matched planning prompt (45K context):** 57.8 against 64.6 tokens per second at temperature 0.7, with 49% against 61% acceptance. Greedy decoding gave 66.6 against 69.3.
     - **Why:** plans repeat paths and identifiers, so the lookup proposes long copies the model then departs from. Each rejection costs a large verification batch. At temperature > 0, lookup drafts also need exact matches, while MTP drafts get rejection sampling.
2. **DFlash 2 on Daytime 27B Q6_K in layer mode:** `qwen27b-q6k-dflash2-with-nighttime`. Retired.
   - **Drafter:** the MTP3 head is replaced by z-lab's `Qwen3.8-27B-DFlash2-GGUF` Q4_K_M (revision `2d9571f`, which includes the 2026-08-24 `dflash.rope.dimension_sections` update), mounted as `/weights/dflash2.gguf` on the RTX 3090.
   - **Depth:** `--spec-draft-n-max 5`. A published sweep peaked at 5; the block size is 8, so llama.cpp caps the depth at 7.
   - **Placement:** `--split-mode layer`. Layer mode gives up tensor parallelism, so it must recover about 30% to match the current configuration. Nighttime is unchanged.
   - **First load (2026-10-07) failed:** with `--device CUDA1,CUDA0`, the draft context aborted with `pre-allocated tensor (output.weight) in a buffer (CUDA0) that cannot run the operation`. The drafter shares the target's output layer, which llama.cpp places on the last device, the RTX 4080 SUPER, while the drafter runs on the RTX 3090.
     - **Recovery:** the backend restart-looped as a failed initializer, so automatic recovery timed out waiting for it (`needs-attention`). The documented repair restored the previous configuration in about 8 minutes, with Nighttime untouched: confirm no active work, stop that container, run `runtime recover`.
     - **Fix:** `--device CUDA0,CUDA1 --tensor-split 40,60` lists the RTX 3090 last, so it holds both the output layer and the drafter, with the same 60/40 share.
   - **Copy drafter:** not combined, because experiment 1 showed it hurts planning.
   - **Result (quick check, against tensor split + MTP3):**

     | Prompt | DFlash 2, layer split | Tensor split + MTP3 |
     | --- | --- | --- |
     | File rewrite | 110 tokens per second | 111 |
     | Short fresh answer | 57.7 | 75.5 |
     | Planning prompt, 45K, temperature 0.7 | 49.7 | 64.6 |
     | Same prompt, greedy | 54.0 | 69.3 |

     DFlash 2 accepted only 40–48% of its drafted tokens on planning text, so it did not recover what layer split loses. The owner declined a benchmark, and the configuration was retired on 2026-10-07. The drafter file stays on the host under `llm/z-lab/Qwen3.8-27B-DFlash2-GGUF/revisions/2d9571f…/`. Revisit it if llama.cpp fixes DFlash 2 under tensor split.
3. **Speculative decoding for Nighttime:** `qwen27b-q6k-with-nighttime-mtp3`. **Adopted:** at the owner's request, Nighttime itself has run this MTP3 setup in every paired configuration since 2026-10-07, under its usual alias `qwen3.8-27b-abliterated-q6_k`. The variant profile and its configuration were then retired. On a host without a vision GPU, Nighttime runs without the draft. Before this change Nighttime had no draft model, while Daytime 27B already got its speed from MTP3.
   - **Mechanism:** the configuration keeps the 27B Q6_K Daytime unchanged and names the Nighttime variant `nighttime-mtp3`. That variant is Nighttime plus the same self-contained base Qwen3.8-27B MTP3 head Daytime uses (unsloth Q4_0, with its own embeddings and output layer), keeping tensor mode.
   - **Draft placement:** the Nighttime pair has about 0.7 and 1.3 GB free, so the head runs on the shared RTX 3080 (`--spec-draft-device CUDA2`) beside both projectors. Only a profile that declares `draft_on_vision_gpu` may do that, and such a profile requires a configured vision GPU. The text model still never uses it.
   - **Context:** the first load at 128K failed: `cudaMalloc` of 564 MiB on the RTX 4080 failed while llama.cpp allocated speculative-decoding buffers. A watchdog stopped the failed initializer, and the runtime restored the previous configuration in 40 s. The variant now runs 96K, which frees about 0.9 GB of K/V across the pair.
   - **Quick check (2026-10-07, before benchmarking):** Nighttime without a draft, then with MTP3.

     | Prompt | No draft | MTP3 | Acceptance |
     | --- | --- | --- | --- |
     | File rewrite | 39.3 tokens per second | 101.8 | — |
     | Short fresh answer | 39.4 | 66.5 | — |
     | 16K planning prompt, temperature 0.7 | 37.8 | 65.7 | 57% |
     | Same prompt, greedy | 37.8 | 64.5 | 55% |

     After load the RTX 4080 has 1.06 GB free, the RTX 3080 Ti 1.5 GB, and the RTX 3080 4.2 GB in use.
   - **Switching:** the head was trained for the original model, not the abliterated one, so acceptance may be lower than Daytime's. In the browser, at that date, switching between configurations that differed only in their Nighttime variant recreated only Nighttime; an unexpected Nighttime change was still refused. (A switch today runs every model of the configuration it selects, whatever the two share — see [browser configuration changes](#browser-configuration-changes).) DFlash 2 for Nighttime is not planned, given experiment 2.

## Service restoration: the host never rests with nothing serving

Every destructive transition on this host has to be survivable without a person, and the path that
puts the machine back has to be exercised by tests against the failures the deploy paths can
actually produce. This house is run by agents. A human in front of a drained router with no lever is
the failure mode, not the fallback.

So the runtime never comes to rest with no backend serving and no automatic action pending. Either a
healthy backend answers with admissions open, or the last-known-good release is being brought back —
now, or on a schedule that does not need anyone at the keyboard.

### What that means when a transition fails

| Situation | Behaviour |
| --- | --- |
| A backend's `/slots` cannot be fetched | It is serving nothing. It is recorded as `unreachable` and never holds a drain open. A response that is not a slot list is recorded as `malformed`, which is not evidence of work either. |
| A drain deadline passes during a restoration | The restoration continues. The router already rejects everything, so there is nobody left to be polite to; aborting there is exactly how a host ends up drained with no backend. |
| A drain deadline passes before any backend was replaced | The operation refuses and has touched nothing. A generation on a backend's own port is legitimate work, and backing away costs nothing yet. |
| A deployment fails after replacing a backend | The previous release is restored through the same finalize path a healthy boot uses: recreate, verify health and generation, republish the catalog, undrain, write the receipt. |
| That restoration fails too | The next attempt is scheduled on a capped backoff (30s, 60s, 2m, 5m, 10m, 15m) and the controller's supervision loop takes it up. Attempts continue until the service comes back. |
| The router rejects a newly published catalog | Publication restores the prior catalog before backend recovery checks drain ownership. The failed catalog must not disable the admin API that recovery uses. |
| The router admin API fails before restoration can begin | The failure advances the retry count and backoff, including failures while checking drain ownership. |

The failure is never left as a condition to notice. `.state/restoration.json` is the durable action:
the configuration to bring back, how many attempts have run, the reason, `next_attempt_at`, and the phases
reached. It is cleared only once a healthy backend is serving with admissions open, and it holds off
`python3 -m runtime.recovery export` while it is outstanding. Each phase a restoration reaches is
also written into `transaction.json` under `restoration`, so what an attempt did is readable
afterwards without a journal.

### Three ways to run the same restoration

There is one implementation — the boot-time path that brought this host back on llama.cpp by itself
after the 2026-10-12 outage — and three ways to reach it:

| Way | When it is used |
| --- | --- |
| The supervision loop | Automatic. A restoration that has come due runs on its own and the page reflects it. |
| **Restore last-known-good** in the runtime page (`POST /api/restore-last-known-good`) | The one action for a machine that is not serving. It names no configuration and expects nothing to have been observed first, and appears on the page whenever the runtime is not serving. |
| `docker exec local-ai-runtime python3 -m runtime restore` | The same call from a shell, including one the browser cannot reach. |

All three hold `runtime.lock` for the whole pass, refuse a router release that has reserved the
runtime, and refuse to start while another operation is running. They do not refuse a runtime that
is mid-transaction, not ready, or already reporting failures — that is the moment restoration is
needed. A drain left set by an attempt that stopped belongs to no live operation, so the
restoration takes it over and clears it.

`GET /api/status` carries the contract: `service` (`serving`, `restorable`, `pending`, `profile`)
and `restoration` (attempts, reason, next attempt, phases). Raw Docker errors stay in the private
journals; the browser is shown the shape of the failure, never its text.

### The release gates

`tests/test_restoration.py` is what keeps this honest, and it runs in CI as part of
`python3 -m unittest discover -s tests -v`:

- a target that starts but never becomes healthy → the previous configuration is restored inside the
  same call, the router is undrained, and a healthy backend is serving;
- the restoration's own first attempt fails → it is scheduled, re-entered, and succeeds with nobody
  touching anything;
- a `/slots` response of the wrong shape → a bounded wait and a recorded decision, never a hang;
- a backend that answers no port at all → treated as idle, so the drain can settle.

## Recover an interrupted update

If the deployed updater cannot launch a candidate at all (for example, releases
before `a0e9b27` put a Docker mount option after the image name), retrying the Portal
action cannot install its fix. Use a previously built, verified candidate image's
updater for this exceptional recovery. Keep the production checkout untouched:
mount that checkout at its existing absolute path and the Docker socket into the
candidate, run as the deployment user with the socket group, and invoke
`python3 -m runtime.update --root <production-checkout>` from `/app` in the image.
Use `--recover` first if the journals still describe an interrupted transaction.
Verify the image's OCI revision against the published commit before invoking it.

This runs the same clean-checkout, fast-forward, candidate-test, validation, drain,
rollback and controller-health gates. Only the updater advances the checkout.
Do not edit the checkout to repair the updater, replace release receipts, or apply
an image by hand. After recovery, verify a normal **Update and restart** action.

```sh
cd /home/astigmatism/apps/local-ai-runtime
scripts/recover-update.sh
```

Recovery requires clean source and an expected revision. It reads the durable update and runtime journals, restores an interrupted runtime transaction when needed, and recreates only the controller using the recorded active image. This clears stale Docker health results from a temporary revision mismatch and applies a fresh bounded readiness wait. If the candidate runtime already succeeded, it completes controller replacement and source advancement without applying the models again. If the previous runtime is restored, it keeps source changes for an explicit retry. It never discards local work.

For a runtime operation interrupted outside the portal updater:

```sh
docker exec local-ai-runtime python3 -m runtime recover
```

If the controller is unavailable, use the already installed candidate image and the same mounts as the updater. From the host checkout:

```sh
python3 - <<'PY'
from pathlib import Path
from runtime.config import read
from runtime.update import Updater
updater = Updater(Path.cwd())
transaction = read(updater.state / 'transaction.json')
updater.candidate(transaction['target']['image'], 'recover')
PY
```

A failed initializer may sit in Docker's restart loop while recovery runs. That no longer stalls it: a backend whose `/slots` cannot be read is serving nothing, and once the router reports it is relaying no work the restoration continues rather than arguing about activity it cannot see. If a pass still fails — a protected backend has drifted, a router release has reserved the runtime, or the release cannot be brought up at all — the attempt is recorded and the next one is scheduled, and the runtime page offers the same restoration as one action. Read the failed backend's logs when a specific backend needs repair, then run the restoration; admission stays paused until verification succeeds. `needs-attention` now means an attempt failed and another is coming, not that the machine needs to be restarted.

## Restore the initial host controller

Use this only to undo the initial migration before a subsequent runtime release or configuration change:

```sh
scripts/migrate.sh restore
```

It requires the initial revision/profile and healthy matching backends. It stops only the new controller, restores the saved host files, removes runtime ownership, and restores the original startup-unit enablement. It does not stop the model servers or remove persistent data. If initial cutover stopped after creating its backup, retain that directory and inspect the failure before running restore; do not delete it to force a fresh cutover.

## Boot verification: separate reboot window

Docker owns controller/model restart supervision after cutover. The controller serves diagnostic status while waiting for Docker, backend health, the existing network, and the router. Its startup operation is idempotent. It refuses stale revisions, interrupted runtime transactions, and unfinished router maintenance.

During an agreed reboot window, verify that the selected configuration remains unchanged, every GPU its models use is assigned correctly, each loaded service passes health checks, router discovery reports the correct aliases/context, the controller becomes healthy, and DSH/Open WebUI can still reach the router. The existing network is preserved; no boot command destroys or recreates it. This test is not performed by staging or by a normal update.

## Optional vision GPU

See [shared vision GPU configuration](shared-vision.md) for a separately selected encoder device, CUDA ordering, memory qualification, and rollback. CPU projector placement remains the default.

## Card power state

Every GPU in the machine has an undervoltage setting the driver will accept: a power limit, a maximum
SM clock, and a NVML V/F offset. Until now the only way to touch it was
`/home/astigmatism/ops/scripts/gpu-undervolt` on Rosalina, over SSH, with the numbers remembered by
hand. The runtime now shows the same thing and writes it: one word per card on the map — a measured
rung's name, `stock`, `custom`, or `power unreadable` — and a panel under the map that reads the
driver, lists the rungs measured for that model of card, and applies one. See
[`docs/ui/8-power-refusal.png`](ui/8-power-refusal.png) for the shape of it and
[`config/undervolt.json`](../config/undervolt.json) for the numbers. Nothing about the script changed;
it stays the way to do this without the page, and it stays the reference this feature was checked
against.

**The split is the usual one.** `config/undervolt.json`, in source, holds the rung tables — the three
rungs per card model, their watts, clock caps and offsets, which one is the card's default, what each
ladder measured and where the evidence lives, and the envelope the values are validated against (a
V/F offset must land on a 15 MHz step inside ±150 MHz, a clock cap must clear 210 MHz, watts must fall
as offsets rise, and a table that breaks any of that is refused rather than half-loaded). Which UUID is
which card model is not a source fact, so `power_plans` in `.state/host.json` can map card UUID to plan
id.

```json
"power_plans": {
  "GPU-1a2b…": "rtx3090",
  "GPU-3c4d…": null
},
"power_image": "local/ai-runtime:git-…"
```

**That table is an override, not a prerequisite.** A ladder is a measurement of one *model of card*,
and the driver reports which model is in the slot, so a card with no entry is matched to the plan
measured for the name the driver gave it — which is how Rosalina's three measured cards got their rungs
without anyone typing three UUIDs into private settings, and why the same page there called them
`custom` and had nothing to offer until this rule existed. An entry is for the two cases a model match
cannot speak for: pointing one card at another plan's numbers, or `null`, which offers a card no rung at
all even though its model has been measured — what a board with a fault on it wants. A card whose model
appears in no table — the RTX 4080, the RTX 3080 — still gets no rungs, the panel says so, and it is
never handed another card's numbers because a 3090 happened to be in the same chassis; it keeps
**Revert** and values by hand, which need no measurement. The panel and `power --plans` both say which
of these a card is in: `host` for the entry above, `model` for the driver's name, `off` for a `null`.
`power_image` is optional and exists for the case where the controller should not use its own image for
the privileged card container.

**The controller has no GPUs, so every read and every write is a container.** One `docker run -i --rm
--pull=never --privileged --user 0:0 --gpus all --network none --label ai-runtime.power=1`, the
project's own image, running `python3 -m runtime.gpucard`, which prints exactly one JSON object and
never a traceback. Cards are named by UUID inside the container rather than selected with
`--gpus device=…`, which is what the script does too: device-level selection works, but it makes a
card invisible to a driver query that has to answer for the whole machine. Root lives in that
container and nowhere else; the controller stays unprivileged.

**Reads are cached, because the driver is slow and the page is not.** A daemon thread walks every card
every 30 seconds into `.state/power/latest.json` plus a 20-entry `.state/power/history.json`, and
`GET /api/status` only reads those files. A card whose driver hangs costs a stale reading and a
"read … ago" on the page, never a stalled poll. The page can also be told to re-read now.

**A write is three driver calls and one read-back**, a couple of seconds, no drain and no pause:
`-pl`, `-lgc`, the NVML offset, then everything read again. Two things refuse it. The maintenance lock
— a switch, a restoration, or a source deployment owns the machine — is a hard 409; the runtime will
not write a card while it is moving the models off it. An unhealthy engine on that card is a 409 too,
unless the request says `override`, which is exactly the script's `--skip-health`: the page shows the
refusal and the tick that means it, and refuses to send the write until the tick is set. The clock
lock cannot be read back on GeForce — there is no clock-lock field and no voltage — so the panel
reports it as unverifiable and shows the observed SM clock beside the cap it asked for instead of
claiming a verification it does not have.

**Nothing is installed in the boot path, deliberately.** These are volatile driver settings: a reboot
returns every card to stock on its own, and that is the way back when a card disagrees with the rung it
was given. The runtime reads them and writes them and never re-applies one by itself, and a
configuration switch leaves a card exactly where it is, because a rung belongs to the card and not to
the model on it. That is also why `tests/test_restoration.py` does not change with this feature: a
power write drains nothing, is refused outright while a lock is held, and cannot leave a router with
nothing serving.

**A power set is the whole machine's power state, under a name.** Four cards running three different
rungs is a state a person wants back, and it is not expressible as four trips to four panels. A set is
one line per card saying *this card, this rung*, in `.state/power/sets.json`, written by the page or by
`power --save-set <name>` — see
[`docs/ui/10-power-sets.png`](ui/10-power-sets.png) for the shape of the whole of it; beside them sits
`stock`, which is not a memory but every card this machine
reports right now, back at the driver's own numbers, and therefore cannot be saved, overwritten or
deleted. Names are one printable line of at most 40 characters, matched case-insensitively because a
name is an id, and at most 24 sets are kept: a way back that has to be searched for is a way back that
does not get used. **A set stores pointers, never copies.** Each line names a rung and the plan that
rung belongs to — plus the watts and offset the driver was read at at save time — and applying the set
writes what the ladder measures *today*. That is deliberate: a set saved before a campaign retuned a
plan should follow the retune, and the page says `the rung has moved since you saved it` with both pairs
of numbers rather than quietly writing the old ones.

**Applying a set is one read pass, one gate, and then the cards.** The pass comes first, because every
decision below is made against what the driver says now and not against a cache up to half a minute
old. The health gate is then taken over every card the set would write, before any card is touched: an
unhealthy model anywhere in the set refuses the whole set, because half a set is a machine in a state
nobody saved, and `override` is the one word that says otherwise. After that each card gets the same
write the panel does — three driver calls and a read-back, under the maintenance lock the panel takes —
and a card whose driver says no is recorded and named while its neighbours carry on, with the reply
saying which is which. Nothing is drained and no request is paused, and every entry in
`.state/power/history.json` says which set it came from.

**A set that does not name a card leaves it exactly where it is, and a card that left is skipped.** Both
halves are the feature, not edge cases. A card added last week is running whatever it was set up to
run, and `apply the saved set` must not mean `reset the new card`: cards in the chassis that the set
does not name are reported as left alone and never written. A card that has gone out of the machine —
pulled, swapped, dead — is a line that resolves to nothing, and stopping there would leave the other
three where they were with no way to say "the rest of it, please". So it is skipped, with one sentence
saying why, and the rest of the set is applied. The four ways a line can fail to fit are told apart,
because they want four different next moves: the card is not in this machine any more; this slot holds
another model of card now, and `sensible` is a number per model of board, so nothing is written there;
the card resolves to another plan, or to none, which `power_plans` in `.state/host.json` is what says;
or the rung it names is no longer in that plan, and the refusal lists the rungs that are. The page,
`power --sets` and the apply reply all read the *same* resolution, so the table an operator read is the
table the driver carries out.

**A save refuses a card it cannot name.** A card sitting on hand-written values cannot be recorded as a
rung, and the state cannot be reconstructed later either, because GeForce has no clock-lock query: so
`--save-set` refuses, names the card, and offers `--omit <card>` — leave that one out on purpose and the
set applies itself to the rest. A card whose driver will not answer is refused for the same reason. A
save writes no card, so it is not refused while a switch has the machine: "what were the cards at,
before this switch moves them" is the question most worth asking then. Sets are read tolerantly and
written strictly — a file with a comma missing costs the page one line of complaint and does not stop
the machine, but a save refuses to rewrite a file it cannot fully read, because losing a set while
reporting a success is the worse failure.

Why the shipped defaults are cautious is in the table's own notes, and the sharpest of them is
[Rosalina's own Xid 31](#what-the-pair-actually-measured-2026-10-20): an RTX 4080 SUPER at 255 W of a
320 W default, `MMU Fault: ENGINE GRAPHICS GPC6`. The 4080 SUPER plan therefore ships `safe` — 270 W —
as its default rung, not the deepest one, and the RTX 4080 plan carries a note saying in the owner's
words that `sensible` stopped the daytime engine; validation catches a table that loses that note.

From a terminal, the same thing:

```sh
docker exec local-ai-runtime python3 -m runtime power                       # every card, as read
docker exec local-ai-runtime python3 -m runtime power --plans               # the table and the mapping
docker exec local-ai-runtime python3 -m runtime power --gpu 3090 --rung sensible
docker exec local-ai-runtime python3 -m runtime power --gpu 3090 --revert
docker exec local-ai-runtime python3 -m runtime power --gpu 3090 --set 320,1905,75 --override

docker exec local-ai-runtime python3 -m runtime power --sets           # every set, and how each fits
docker exec local-ai-runtime python3 -m runtime power --save-set service --omit "RTX 4080"
docker exec local-ai-runtime python3 -m runtime power --use-set service  # and --use-set stock
docker exec local-ai-runtime python3 -m runtime power --delete-set service
```

`--gpu` and `--omit` take a UUID or enough of a card's name to be exactly one card; `RTX 4080` is not,
on a machine that also has an `RTX 4080 SUPER`. To see the panel without a card in front of you,
`python3 scripts/preview-ui.py --port 8899 --power mixed` draws every state the driver can report,
`--power gate` stops an engine so the refusals can be read, and `--power sets` leaves three saved sets
behind — one that fits, one naming a card that left the chassis, and one pointing at a slot whose card
is now another model — so every line a set can say is on the screen at once.
