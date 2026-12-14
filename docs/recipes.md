# AI Runtime recipes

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

Install rechecks both registries, the deployed revision and the active release under the maintenance locks. It checks all referenced files and engine images, validates Compose and runs the pinned adapter's argument builder in an isolated read-only container. The exchange requires Linux and both directories on the same filesystem. The controller reconciles the current selection. Editing an active launch can drain and reload it. Adding an inactive choice leaves the active launch in place. Select a new recipe in the normal picker or use the controller CLI.

```sh
docker exec local-ai-runtime python3 -m runtime apply --profile my-trial
docker exec local-ai-runtime python3 -m runtime check
docker exec local-ai-runtime python3 -m runtime.recipes show
```

The controller checks live GPU assignments, context, slots, generation, the inference child's arguments and vision placement before publication. Locked tables also have a residency check. On failure the ordinary transition restores service and a failed install reverses the directory exchange. After success the candidate path contains the previous registry. To undo the edit, keep the active ID in that registry, preview it again, and install it with the fresh digest. Switch back to a common ID first if needed. Keep one verified previous registry and the pre-migration backup until rollback is no longer needed. Remove only superseded candidate directories you created. The generated launch file lives inside the backend container's temporary directory. Leave active and recovery receipts and their referenced assets intact.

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
        "vision": "card-a",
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

The text list controls model stage order. Docker receives the unique cards in host bus order. The adapter derives container indices and the two split boundaries 14 and 27. This example uses three cards in total because the image encoder shares the first one. Specifying a fourth card for vision reserves four. Omit vision to run text only. A single service may leave any cards free.

| Setting | Default and constraints |
| --- | --- |
| Recipe | Supply `id`, `hosts`, `services` and `schema_version`. Optional `variant_label` describes the configuration in the picker. The first service is the default model. |
| Service | Supply `id`, `host_port`, `model`, `quantization` and `placement.text`. The engine comes from the selected variant. Optional `aliases` defaults to an empty list. Each simultaneous service needs its own workspace, ID, container, port and text cards. Services may share a dedicated vision GPU. |
| Placement | Use inventory keys or full UUIDs. `stage_order` defaults to `as_given`. Choose `auto` to allow engine reordering. `layer_counts` defaults to `auto`. Manual positive counts must cover every layer and every selected text card. For an alternate projector use `"vision": {"device":"card-a","projector":"my-projector"}`. |
| Context | 131072 tokens per slot, one slot, no RoPE scaling. Two slots need a solo service and explicit adapter support. The total must fit the router limit. Linear scaling needs `scale`. YaRN also needs `original_tokens`. |
| KV and working memory | INT8 by default, up to 32768 resident tokens. Zero omits the resident override. Prefill and expert cache default to `auto`, VRAM reserve to 512 MiB. A valid layout can still exceed physical VRAM or host RAM. |
| Engram | Uses the variant's named table when present. Placement defaults to `auto`. Options are `direct` and `locked_ram`. Staging in tmpfs defaults to false and needs locked RAM with equal memory and swap limits. Table format follows its pinned file. |
| Draft | Uses the variant's draft when present. Explicit `"runtime": null` disables it. Depth defaults to 3. The Qwen4 adapter fixes the minimum probability at 0.5. |
| Sampling | `thinking` by default, also `instruct` or `off`. Set `thinking` and `effort` explicitly for engine-specific reasoning. Tool call recovery and reasoning close retry default to false on supporting adapters. |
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

## One-time migration

For an unversioned registry of prepared Strata profiles, `python3 -m runtime.recipes migrate --inventory PATH --binaries PATH` inside the controller creates a candidate. The inventory file is the GPU mapping above. The binaries file maps each engine ID to its installed `engine` and `vision` executable paths. Migration reads existing workspace settings once, captures all services and hashes prepared files. Inspect the results and use the standard preview and install steps. Legacy argument-vector backends retain their existing launch path.
