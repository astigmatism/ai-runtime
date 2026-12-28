# AI Runtime recipes

**Agents** -- use the [configuration runbook](recipe-runbook.md) to translate a user's request into a selection, then use this reference for field names and constraints. Read the target machine's `.state/AGENTS.md` when present. Its local choices and working settings take precedence over the synthetic values below.

A version 2 recipe describes one selection in the configuration picker. It can start one or more Strata services. The controller resolves cards and files on the server, builds a new server configuration for each start, and verifies what the inference process actually received. Old unversioned profiles still use their original launch path.

## Make a change on one machine

Work from the deployment directory as its operator. Only edit a staged copy. All recipe data stays in the machine's Git-excluded state directory. These examples assume the normal controller container name and a state directory mounted at the same absolute path inside the controller.

```sh
docker exec local-ai-runtime python3 -m runtime list
docker exec local-ai-runtime python3 -m runtime.recipes stage
```

The first line of the second command gives the path of a new candidate directory. Set `candidate` to its **basename**, including the `recipe-candidate-` prefix. Inspect the JSON files in `.state/$candidate`. For a new choice, copy a similar recipe, give it a new filename and matching `id`, and append the ID to `registry.json` under `profiles`. Keep the registry's schema version at 1. A recipe body uses version 2. Keep the active ID present. No source checkout, image rebuild or application update is involved.

For a trial of the same model, keep the service ID if the router should see the same identity. Give a different model its own service ID and display name. Drop a copied `container_name` to derive the container name and internal network alias from the new service ID. Review the published aliases, port and variant label. Only one configuration can be active at once.

```sh
candidate=recipe-candidate-REPLACE
docker exec local-ai-runtime python3 -m runtime.recipes preview --candidate "$candidate"
```

Review the active selection, which launches would change, service UUIDs, ordinals, effective server settings, paths and hashes. Preview renders configuration. It does not allocate VRAM. Copy the top-level `expected` digest from the final preview.

```sh
expected=REPLACE_WITH_DIGEST
docker exec local-ai-runtime python3 -m runtime.recipes install --candidate "$candidate" --expected "$expected"
docker exec local-ai-runtime python3 -m runtime list
```

Install rechecks both registries, the deployed revision and the active release under the maintenance locks. It checks all referenced files and engine images, validates Compose and runs the pinned adapter's argument builder in an isolated read-only container. The exchange requires Linux and both directories on the same filesystem. The controller reconciles the current selection. Editing an active launch can drain and reload it. Adding an inactive choice can change the published list of offline aliases. Review both the active launch and catalog before installation. Select a new recipe in the normal picker or use the controller CLI.

```sh
docker exec local-ai-runtime python3 -m runtime apply --profile my-trial
docker exec local-ai-runtime python3 -m runtime check
docker exec local-ai-runtime python3 -m runtime.recipes show
```

The controller checks live GPU assignments, context, slots, generation, the inference child's arguments and vision placement before publication. Locked tables also have a residency check. On failure the ordinary transition restores service and a failed install reverses the directory exchange. After success the candidate path contains the previous registry. To undo the edit, keep the active ID in that registry, preview it again, and install it with the fresh digest. Switch back to a common ID first if needed. Keep one verified previous registry and the pre-migration backup until rollback is no longer needed. Remove only superseded candidate directories you created. The generated launch file lives inside the backend container's temporary directory. Leave active and recovery receipts and their referenced assets intact.

**The same edit from the page.** One existing configuration body can be hand-edited and saved from the runtime page -- **Edit** on its row -- and saving runs this section's act from a browser: a private copy of the machine's home, the edited body written into it, every configuration this machine offers rendered out of that copy, and the two directory names exchanged atomically before the ordinary transaction. Saving the configuration that is serving redeploys it, because the transaction a save runs is the transaction a switch runs; saving any other changes what the machine offers and republishes the catalog if that moved. A body that is not a configuration is refused before a receipt exists, and the refusal names the rule it broke. A save that does not complete puts the body back byte for byte and leaves the machine serving the release that last served; a save interrupted between the exchange and the transaction is put back by the replacement controller on its next status cycle, which is the one case no in-process reversal can see. The page edits one body in place and keeps its ID. It does not stage, rename, register or retire, and it does not touch `registry.json`, the library, or the model bodies beside the configuration bodies -- those stay terminal acts, and [the runbook](recipe-runbook.md) is the whole of them.

## Example recipe

The names below are examples. Substitute names already defined in the local library and host settings.

```json
{
  "schema_version": 2,
  "id": "my-trial",
  "hosts": ["my-server"],
  "services": [
    {
      "id": "my-model",
      "host_port": 18085,
      "model": "prepared-model",
      "quantization": "UD-Q6_K_XL",
      "placement": {
        "text": ["card-a", "card-c", "card-b"],
        "vision": "card-d",
        "layer_counts": [14, 13, 13]
      },
      "context": {"tokens": 524288},
      "kv": {"format": "int8", "resident_tokens": 32768},
      "draft": {"runtime": "my-draft", "depth": 3, "min_p": 0.5},
      "engram": {"artifact": "my-table", "placement": "locked_ram"},
      "prefill_tokens": 4096,
      "expert_cache": "auto",
      "vram_reserve_mib": 512
    }
  ]
}
```

The text list controls model stage order. Docker receives the unique cards in host bus order. The adapter derives container indices and the two split boundaries 14 and 27. This example uses three text cards and a dedicated fourth GPU for the image encoder. The encoder can share a text card of its own service if the operator requests co-location. Omit vision to run text only. A single service may leave any cards free.

| Setting | Default and constraints |
| --- | --- |
| Recipe | Supply `id`, `hosts`, `services` and `schema_version`. Optional `variant_label` describes the configuration in the picker. The first service is the default model. |
| Service | Supply `id`, `host_port`, `model`, `quantization` and `placement.text`. The engine comes from the selected variant. Optional `aliases` defaults to an empty list. Each simultaneous service needs its own workspace, ID, container, port and text cards. Services may share a dedicated vision GPU. |
| Placement | Use inventory keys or full UUIDs. `stage_order` defaults to `as_given`. Choose `auto` to allow engine reordering. `layer_counts` defaults to `auto`. Manual positive counts must cover every layer and every selected text card. For an alternate projector use `"vision": {"device":"card-a","projector":"my-projector"}`. |
| Context | 131072 tokens per slot, one slot, no RoPE scaling. Two slots need a solo service and explicit adapter support. The current router limit is 1,048,576 tokens for the product of slots and tokens per slot. Linear scaling needs `scale`. YaRN also needs `original_tokens`. |
| KV and working memory | INT8 by default, up to 32768 resident tokens. Zero omits the resident override. Prefill and expert cache default to `auto`, VRAM reserve to 512 MiB. A valid layout can still exceed physical VRAM or host RAM. |
| Engram | Uses the variant's named table when present. Placement defaults to `auto`. Options are `direct` and `locked_ram`. Staging in tmpfs defaults to false and needs locked RAM with equal memory and swap limits. Table format follows its pinned file. |
| Draft | Uses the variant's draft when present. Explicit `"runtime": null` disables it. Depth is 1 through 16 and defaults to 3. Remove depth and minimum probability when disabling the draft. The Qwen4 adapter fixes the minimum probability at 0.5. |
| Sampling | `thinking` by default, also `instruct` or `off`. The optional `thinking` string is `on` or `off`. The optional `effort` string is `none`, `low`, `medium`, `high` or `max`. Tool call recovery and reasoning close retry default to false on supporting adapters. |
| Conversation cache | Off by default. A positive `mib` budget also needs `min_free_mib`. Optional `slots` and `min_tokens` refine the enabled cache. The default minimum is 1024 where available. |

## Add models and options without a source release

`library/index.json` is a trusted, version 2 asset inventory. Keep it local and free of secrets. The controller consumes prepared packs. Importing or converting raw weights into a usable pack is a separate model preparation step.

1. In the staged library, copy a compatible entry under `models` or add an entry under `models[model].variants[quantization]`. Match the variant's `quantization` and choose a pinned `engine`, `family`, layer count, workspace, pack, tokenizer, native files, source GGUF and all shard mounts. Copy the appropriate server template, vision inputs, container settings and router catalog. Check the catalog's revision, quantization, capabilities and display labels. Do not reuse assets by changing only their label.
2. Each `artifacts` entry has a model-root-relative `path`, read-only `target` under `/weights`, byte count `bytes` and lowercase `sha256`. Include every prepared input in `prepared` with the same file fields except `target`. Workspace files are addressed under `/data`. Include the index, dense pack, tokenizer, native files and any expert, draft, projector or control-vector inputs. Keep logs and mutable settings out of the pinned files.
3. Reference a compatible entry in `tables` by family and file, `drafts` by family, target and artifacts, or `projectors` by family, revision and file. Set the variant's `table_target` for an external table. The adapter flags declare `kv_formats`, `draft_style` and optional `parallel` support. The model's `static_args` maps additional fixed backend flags to arrays of strings.
4. For new local files without hashes, omit their `bytes` and `sha256` and run `docker exec local-ai-runtime python3 -m runtime.recipes pin --candidate "$candidate"`. This records local file identities, preserves existing pins and previews the candidate. Verify the source of new files independently. Install checks their contents.
5. For a new GPU, update the machine's `bus_order` in host settings and `inventory` in the staged library to match physical order and UUIDs. Each inventory item supplies `uuid`, human-readable `name`, CUDA `arch` as digits, and optionally `memory_mib`. Use a distinct key for each physical card. Reload the controller after host settings change.

Declare additional engine arguments under `extensions[engine_id]`. For example, an engine supporting a new numeric option could declare `"chunk": {"flag":"--chunk","type":"int","min":1,"max":64}`. A service can then specify `"extensions":{"chunk":8}`. The other types are `number`, `switch` and `enum` with a `choices` array. Managed arguments cannot be overridden this way. Do not declare options until the pinned engine supports them.

A compatible locally installed engine can be pinned under a new ID in `engines` with an existing adapter ID in `adapter`, plus `tag`, `image_id`, `revision` and `cuda_architectures`. The same server entrypoint, argument builder and runtime contract must work. A new backend protocol, unsupported model architecture or missing engine capability needs separate integration. The runtime cannot infer model compatibility or exact memory fit from filenames.

An adapter that maps `--reasoning-close-retry` carries a `reasoning_close_retry` receipt naming the image its entry point was verified against. A pin re-points the adapter at a different image, so the adapter's receipt no longer describes it; a pin whose image is an overlay rebuilt from the same entry point carries its own `reasoning_close_retry` receipt (`image_id`, a `why`, and optionally the `entrypoint_sha256` the receipt attests) recorded when that image was built. Without it, a configuration stating the setting -- or any configuration on an adapter that states it for every launch -- refuses to render rather than promise recovery the pinned image may not carry.

## The DeepSeek-V4.1 family

`family: deepseek41` (the server template's `arch` or the engine program name say the same) renders the engine's own argv instead of the packed-engine vocabulary. Its engine (`strata-dsv41`) is a strict-argparse program that loads the GGUF shards directly -- a zero-pack-step family -- so `--pack`, `--native`, `--native-dense-gguf`, `--ple-gguf`, `--ple-io`, `--expert-cache`, `--prefill`, `--vram-reserve-mib`, `--kv`, `--kv-resident`, `--mtp`, `--spec` and `--spec-min-p` never reach its command line, and a flag it does not know aborts the start. What it takes instead:

| Recipe setting | Engine flag | Note |
| --- | --- | --- |
| the variant source | `--model <shard one>` | The engine discovers the shard set from it; the sidecars anchor on it. |
| the engram table | `--engram <table target>` | Stated explicitly: the family's auto-wire only recognises its own engram filenames beside the model, and a table mounted under its original shard name is missed. `--ple-gguf` stays the declared setting the tmpfs staging and the residency check anchor on. |
| the draft runtime | `--dspark-gguf <drafter>` and `--dspark-block <depth>` | A DSpark drafter is a single GGUF, not the packed MTP runtime's four files; a stated `min_p` has no flag behind it and is refused. Removing the draft forces the engine's own off. |
| `prefill_tokens` | `--prefill-chunk` | `auto` leaves the engine's own choice. |
| `vram_reserve_mib` | `--reserve-mib` | |
| `expert_cache` | `--no-expert-cache` when `0` | The engine keeps its cache on by default; a slot count is refused. |
| `context.tokens`, slots | `--max-context` | The engine carries its own RoPE scaling; `rope_scaling` other than `none` is refused. |
| the placement | the engine balances its own split | The layer split is stated for the record; this engine accepts the flag to say so. |

Vision runs through the engine's own picture tower, not a reader process: the projector mount becomes a run-config key the engine's kind adapter wires (`--mmproj`, `--vision-mode gpu`, `--vision-resident`), the vision card joins the engine's visible set and leads it -- the engine places its tower on its first device -- and the container's GPU list is stated in order so nothing reorders it. A dedicated vision card is chosen to encode on a GPU; the engine's own rule is a CPU tower below about 22 GiB of discrete VRAM.

The apply-time checks follow the family: the live-process probe finds the `strata-dsv41` child by its `--model` argument, and a RAM-only engram there is verified by the tmpfs it was staged on and every page of it in memory (mincore), because this engine streams the table's rows and keeps no mlock contract.

## Library field map

Use the deployed [compiler](../runtime/recipe.py) and a compatible local variant as the exact template. Library keys outside the supported schema and unknown recipe fields can prevent the full registry from rendering.

| Object | Fields and checks |
| --- | --- |
| Library | `schema_version` 2, `inventory` and `models`. Define `tables`, `drafts`, `projectors`, `engines` and `extensions` as needed. |
| Model | `variants` maps the exact quant key to a prepared variant. Pin the engine and asset identities together. |
| Variant identity | `quantization`, `family`, `engine`, `layers`, `source`, `workspace`. The source is a mounted GGUF target, starting at shard one for a split model. Workspace is a path relative to the model root. |
| Pack | `pack`, `native`, optional `native_dense` and `expert_profile`, `artifacts` and `prepared`. Include `index.txt`, `dense.bin`, all tokenizer files and other required derived files. Runtime startup does not generate a pack. A `deepseek41` variant needs no packed index or dense file -- the engine loads the shard set directly -- but the tokenizer files are still required. |
| Adapter | `server` supplies the in-image `exe`, `tokenizer`, model, working directory, libraries and other adapter settings from the template. `vision` supplies the vision executable, projector and model inputs. Keep executable paths under `/opt/strata`. GPU indices, parallelism and the final argument list are generated. A `deepseek41` variant's `server` names the `strata-dsv41` program and its `arch`; the projector mount is generated into the run-config keys the engine's kind adapter reads. |
| Catalog and container | `catalog` supplies backend kind, revision and capability facts including explicit `capability_profile.nsfw`. Preserve the router output policy. Use an existing compatible `container` template. Separate controller-derived GPU and model settings from container environment. |
| Optional controls | `flags.kv_formats`, `flags.parallel`, `flags.draft_style` (`native` or `qwen4`), `options` for compatible setup defaults and `static_args` for additional fixed, unmanaged options. No shell snippets. |
| Standalone table | Variant `engram` selects a compatible library table and `table_target` sets its mount location. The service can override the table ID. Do not mount a second file at the same target. A required table cannot be turned off by setting its name to null. |
| Draft | Variant `draft` selects the default named runtime. A draft entry contains `family`, `target` and `artifacts`. Include `dense.bin`, `dense.txt`, `experts.bin` and the adapter's fourth input, `experts.txt` for Qwen4 or `draft_vocab.bin` for native. A `deepseek41` draft is a single DSpark GGUF instead, and its depth is the engine's drafter block size. Files can also be pinned in the prepared workspace. |

For each new engine, quant or artifact, test a candidate with the [preflight procedure](recipe-runbook.md#4-preview-and-review). The argument builder can detect dropped settings. Only a live trial can establish that the requested workload actually fits.

## One-time migration

For an unversioned registry of prepared Strata profiles, `python3 -m runtime.recipes migrate --inventory PATH --binaries PATH` inside the controller creates a candidate. The inventory file is the GPU mapping above. The binaries file maps each engine ID to its installed `engine` and `vision` executable paths. Migration reads existing workspace settings once, captures all services and hashes prepared files. Inspect the results and use the standard preview and install steps. Legacy argument-vector backends retain their existing launch path.
