# Agent runbook for model configurations

Use this when someone names a model, engine and criteria and asks you to make a configuration. Start on the **target deployment host**. Read its `.state/AGENTS.md` if present. The machine's registry, asset library and running processes supply the facts. The [recipe reference](recipes.md) supplies the field rules.

**The runtime page does one part of this, and no more.** A configuration's whole body can be hand-edited and saved from that page — **Edit** on its row — and saving is this runbook's stage-edit-preview-install act reached from a browser: the body is written into a private copy of the machine's home, every configuration this machine offers is rendered out of that copy, and the two directory names are exchanged atomically before the ordinary transaction runs. Saving the configuration that is serving redeploys it, because the transaction a save runs is the transaction a switch runs; saving any other changes what the machine offers. A save that does not complete puts the body back byte for byte and leaves the machine serving the release that last served. What the page does not do is the rest of this document: it edits one existing configuration body in place and keeps its ID, so registering a new configuration, `registry.json`, the library, model bodies, renames and retirements remain terminal acts — each of those changes what the machine *is* rather than one of its measurements.

**Example request** — “Give me a second configuration of the current model on the same Strata engine. Keep the cards, vision and context. Try a 1,024-token prefill chunk. Save it in the picker and leave the current one running.”

The worked example follows that request. Replace its illustrative settings with the actual request. The user should not have to supply JSON, UUIDs, pack locations or command-line switches.

| User intent | Completion evidence |
| --- | --- |
| Inspect, propose, estimate or preview | A resolved plan and any blockers. Stop before install. |
| Save, add or register | A new permanent entry in the host's live picker. Verify the previous launch remains active. A staged file or an example directory alone does not count. |
| Switch, use now or try it for a while | Install if needed, apply the requested profile, verify live inference and routing, and leave it active. Keep the prior selection available. |
| Test and restore | Record the previous profile and digest, run the authorized test, then switch back and verify the original release. |
| Modify an existing selection | Preserve its identity. If active, install can drain requests and reload it. Account for that before proceeding. |

The common path is [discover](#1-discover-the-machine) → [choose](#2-resolve-the-request) → [stage](#3-stage-a-new-selection) → [preview](#4-preview-and-review) → [register](#5-register-and-confirm-visibility). [Activate](#6-activate-only-when-requested) when requested. For missing assets see [new models](#8-add-a-prepared-model-or-engine). For failures see [recovery](#9-recover-and-clean-up).

## 1. Discover the machine

Use a Bash session in the deployment root with Docker, Python 3 and jq. Keep variables in that same shell. All examples assume the standard controller name and a private state mount at the same absolute path inside the container. Use the actual name and mount on a different installation. Never print the full environment, host settings, launch plan or conversation logs into a shared transcript. Use an existing authenticated session or an interactive credential prompt.

```bash
set -euo pipefail
umask 077
controller=local-ai-runtime
runtime_cli() { docker exec "$controller" python3 -m runtime "$@"; }
recipe_cli() { docker exec "$controller" python3 -m runtime.recipes "$@"; }
runtime_status() { docker exec "$controller" curl -fsS http://127.0.0.1:8080/api/status; }
test -r .state/host.json
home_dir=$(jq -er '.profiles_dir' .state/host.json)
test "$(dirname "$home_dir")" = "$(realpath .state)"
test -f "$home_dir/registry.json"
test -f "$home_dir/library/index.json"
jq -r '.host_id' .state/host.json
previous=$(jq -er '.bundle.profile' .state/active.json)
baseline=$(jq -er '.bundle.config_sha256' .state/active.json)
jq -c '{phase,profile,started_at,finished_at}' .state/transaction.json
runtime_status | jq '{ready,profile,revision,deployed_revision,
  published:.publication.configuration,models:[.services[]|{model,healthy,processing}]}'
runtime_cli list
jq '{profiles,default_profile,renamed,retired}' "$home_dir/registry.json"
```

Confirm the expected machine, a stable transaction, matching running and deployed revisions, and a healthy current service. If an operation is in progress, let it finish and refresh these facts. If the library is absent or the recipe bodies are still unversioned, check the runtime version and [migration procedure](recipes.md#one-time-migration). A development clone cannot tell you what this machine offers.

```bash
jq -r '.models | to_entries[] | .key as $model | .value.variants |
  to_entries[] | [$model,.key,.value.engine,.value.family,.value.layers,
  (.value.engram // "-"),(.value.draft // "-")] | @tsv' "$home_dir/library/index.json"
jq '{cards:(.inventory|map_values({name,arch,memory_mib})),
  tables:(.tables // {} | map_values({family,bytes:.file.bytes})),
  drafts:(.drafts // {} | map_values({family,target})),
  projectors:((.projectors // {})|keys),local_engines:((.engines // {})|keys)}' "$home_dir/library/index.json"
nvidia-smi --query-gpu=index,name,pci.bus_id,memory.total,memory.used --format=csv
```

The columns are model key, quantization, engine ID, family, layer count, default table and draft. Compare `nvidia-smi --query-gpu=uuid,pci.bus_id,name --format=csv` privately with `inventory` and `host.json`'s `bus_order` when hardware has moved or names repeat. Do not assign by a remembered ordinal.

## 2. Resolve the request

| Term | Where to find the value | Decision |
| --- | --- | --- |
| Model and revision | `library/index.json → models` and the variant's `catalog`, `source` and pins | Match publisher, fine-tune, family and revision. Similar display names can use entirely different packs. |
| Engine | Variant `engine` → `config/shared.json → engines` or local `library.engines` | Match the requested version to the installed pinned image. A service override must equal the variant engine. |
| Quant | Exact key under `models[model].variants` | Select the prepared variant. Renaming a Q8 mount to Q6 cannot convert weights. |
| Configuration ID | Recipe filename, body `id` and registry `profiles` | The picker uses this name. Keep it unique across live, renamed and retired IDs. |
| Service ID | `services[].id` | Direct client model ID and Compose service key. Reuse it for the same identity. Give a different identity a fresh ID and remove a copied `container_name`. |
| Client alias | `services[].aliases` | Preserve an existing route when the request calls for continuity. Two alternatives can expose the same alias. Concurrent services must have distinct aliases. Operator display overrides in `.state/aliases.json` are separate. |
| GPU count | `placement.text` in stage order and `placement.vision` separately | Follow the host's utility-card convention. Compare unique reservations with the requested roles. Omitting vision disables image input. |
| Context, KV, draft, table and caching | Nearest working service and its variant, then [defaults](recipes.md#example-recipe) | Carry forward the user's other constraints. Check family, file identity and units. A context slot is separate from a parked conversation. |

First check if a registered selection already matches. Compare recipe data, rendered settings and the user's requested scope. Avoid creating duplicates. For a new selection, choose the closest **working** recipe for that model, quant and adapter. Prefer a working local split over a guessed split. If two choices matter to the result and the request and local guidance cannot resolve them, ask only about that difference.

For a manual split, give one positive count per text card adding up to the variant's layer count. A list of `[16,12,12]` means layers 0–15, 16–27 and 28–39. The engine takes boundaries `16,28`. Set `stage_order` to `as_given`. With automatic splitting, `as_given` still preserves order. Setting `stage_order` to `auto` permits reordering. Docker sees the union of reservations in bus order, so a separate encoder may take device 0 while text starts at 1.

## 3. Stage a new selection

The example clones a single-service v2 recipe. In a fresh shell, rerun discovery, recover the exact candidate basename from your notes and set `candidate_path="$(realpath .state)/$candidate"`. Recheck its contents against the live registry. A directory from a completed install is a backup. Replaying the cloning step can create a second stage. Use the discovered base and choose a new ID for the real task. A staged directory is private to this edit. Never place previews, notes or extra JSON files in its root. The first output line of `stage` is a path, while `--candidate` takes only its basename. Consume all of stdout to avoid a broken pipe.

```bash
base="$previous"
target=trial-prefill-1024
label='Experiment · 1024-token prefill'
changes='{"prefill_tokens":1024}'
jq -e '.schema_version == 2 and (.services | length) == 1' "$home_dir/$base.json" >/dev/null
jq '.services[] | {id,aliases,host_port,model,quantization,engine,placement,context,
  kv,engram,draft,prefill_tokens,vram_reserve_mib,conversation_cache}' "$home_dir/$base.json"
candidate_path=$(recipe_cli stage | sed -n '1p')
candidate=$(basename "$candidate_path")
[[ "$candidate" == recipe-candidate-* ]]
test "$candidate_path" = "$(realpath .state)/$candidate"
printf 'Staged %s\n' "$candidate"
```

`changes` replaces whole top-level service fields. For nested fields such as `placement` or `context` supply the complete desired object, including the vision card or scaling policy to retain. When changing model identity, set `id`, `display_name`, `aliases` and the exact `model` and `quantization`. Review inherited `engine`, `engram`, `draft`, `extensions` and adapter-specific settings. Remove obsolete fields explicitly in the staged file.

```bash
python3 - "$candidate_path" "$base" "$target" "$label" "$changes" <<'MAKE_RECIPE'
import json, re, sys
from pathlib import Path
directory, base, target, label, raw = sys.argv[1:]
root = Path(directory)
assert root.resolve().parent == Path('.state').resolve()
assert root.name.startswith('recipe-candidate-') and not root.is_symlink()
assert re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.+-]{0,127}', target)
registry = root / 'registry.json'
record = json.loads(registry.read_text())
assert base in record['profiles']
assert all(target not in (record.get(k) or {}) for k in ('profiles','retired','renamed'))
body = json.loads((root / (base + '.json')).read_text())
assert body['schema_version'] == 2 and len(body['services']) == 1
service = body['services'][0]
changes = json.loads(raw)
if changes.get('id', service['id']) != service['id']:
    service.pop('container_name', None)
service.update(changes)
body.update(id=target, variant_label=label)
with (root / (target + '.json')).open('x') as output:
    json.dump(body, output, indent=2, ensure_ascii=False)
    output.write('\n')
record['profiles'].append(target)
registry.write_text(json.dumps(record, indent=2, ensure_ascii=False) + '\n')
MAKE_RECIPE
```

**Editing an existing ID** — stage a fresh copy, set `target` to that ID and edit only its staged service fields. Skip the cloning block. Keep its registry entry, aliases and unrelated fields intact.

**Multiple services** — start from a working multi-service body. Review every service, including siblings. The first is the default model. Give simultaneous services distinct containers, model IDs, text cards, workspaces, ports and aliases. Multiple services can share a dedicated vision card. A vision GPU may share its own service's text assignment only when the host policy permits it. Never place it on another service's text card. Keep one slot per service.

## 4. Preview and review

```bash
diff -qr "$home_dir" "$candidate_path" || test "$?" -eq 1
review=$(recipe_cli preview --candidate "$candidate" | jq -ce --arg target "$target" '
  . as $p | .preview[$target] | select(. != null) |
  {expected:$p.expected,active:$p.active,active_digest:$p.preview[$p.active].digest,
   active_launch_changes:$p.changes_launch[$p.active],target_digest:.digest,
   files:(.artifacts|length),services:[.services[] |
    {id,reservation_count:(.placement|length),plan:(.recipe |
      {model,quantization,names,indices,vision_name,vision_index,stage_order,split,
       engram,draft,depth:.server.qwen4_mtp_spec,slots:.server.parallel})}]}')
printf '%s\n' "$review" | jq .
expected=$(jq -er '.expected' <<<"$review")
```

For the worked example, only the new file and registry should differ. Inspect the staged body. Check that model, context, placement, vision and aliases match the request. `changes_launch` compares each candidate to what is **currently serving**, so true for an unrelated inactive profile can be normal. A changed active digest with an unchanged launch can reflect offline aliases. Inspect this carefully before installing. To inspect the actual backend options locally, look at `.preview[$target].services[].recipe.server.args` in the full preview. Some server options live outside that list, including vision placement and Qwen4 MTP depth. Use the top-level `expected` value. Neither the current digest nor the target digest authorizes an install.

For a deeper check run the following block. It inspects every service of the target, compares file metadata and existing verified hashes, checks Compose and invokes the pinned image's argument builder with read-only mounts, no GPU request and no network. It creates disposable containers. It does not drain or start inference. A false checksum result here means one or more receipts need verification. Install validates missing receipts before exchange. For an immediate integrity check without recording receipts, change the validation line to `c.validate(bundle, full_hash=True)`. This rereads every referenced file and may take several minutes.

```bash
docker exec -i "$controller" python3 - "$candidate" "$target" <<'CHECK_RECIPE'
import json, subprocess, sys
from runtime import recipe, recipes
from runtime.controller import Controller
from runtime.system import System
c = Controller(system=System(readonly=True))
bundle = recipes.preview(c.config_dir, c.host, c.state/sys.argv[1])[sys.argv[2]]
receipt = c.validate(bundle)
print("Files", receipt['artifacts'], "all hashes verified", receipt['all_checksums_verified'])
subprocess.run(['docker','compose','-f','-','config','--quiet'],
               input=json.dumps(bundle['compose']), text=True, check=True)
for entry in bundle['manifest']['services']:
    cfg = bundle['compose']['services'][entry['service']]
    recipe.check_adapter(System(), entry, cfg)
    print(entry['service'], cfg['image'], entry['context_tokens'], entry['parallel_slots'],
          'locked table required', entry.get('require_ple_ram',False))
CHECK_RECIPE
```

**Preview ends here.** For a dry run, report the planned differences and the candidate name if keeping it. No VRAM allocation, generation or full-window performance has been proven.

## 5. Register and confirm visibility

Use this block only for an intended save. The guard below is for an additive experiment that should leave the current model running. A planned edit to the active recipe needs its own review of the launch difference. Recheck the original selection and the full diff if the active ID, revision or files moved. Do not automatically accept a newer digest.

```bash
test "$(jq -r '.bundle.profile' .state/active.json)" = "$previous"
test "$(jq -r '.bundle.config_sha256' .state/active.json)" = "$baseline"
jq -e --arg previous "$previous" '.active == $previous and .active_launch_changes == false' \
  <<<"$review" >/dev/null
recipe_cli install --candidate "$candidate" --expected "$expected"
runtime_cli list
runtime_cli gate --profile "$target"
```

`runtime.recipes install` exchanges registry directories and reconciles the current ID. `runtime install` is for the first adoption-free startup of an empty machine. They are different operations. Install validates the entire candidate, including inactive choices. A catalog difference can trigger a drain even if no backend needs replacement. The old registry now occupies `$candidate_path`. Label and retain it outside the live tree. Never run the install block twice on that directory by habit.

```bash
runtime_status | jq --arg target "$target" '{
  ready,profile,items:[.configurations.selectable[] | select(.profile == $target) |
  {profile,variant_label,service_ids,reasons}]}'
```

The API is cached. Recheck until the expected ID appears exactly once, the current selection is correct and readiness returns. Check any refusal reason and the actual picker when available. A successful `gate` only checks known refusal conditions. Verify all intended services and the previous profile remain selectable. For a save-only change, compare `jq -r .bundle.config_sha256 .state/active.json` with `$baseline`. Investigate differences, including changes to offline aliases. Finish here if the request was only to save.

## 6. Activate only when requested

Start with a clear maintenance state. Record the old ID and digest before applying. If the target was already installed, initialize the variables from step 1 and set `target` to its exact registered ID. Skip the staging and install sections.

```bash
runtime_cli gate --profile "$target"
runtime_cli apply --profile "$target"
```

Use one transition. The controller drains through the router, allows current work to finish, starts the required services, verifies the backend and publishes the catalog. Large models take minutes. A lost SSH client does not establish whether a transition failed. Reconnect and read status before any retry.

In another terminal in the same deployment directory, inspect the transaction and the model containers. A transaction may still name a previous operation during preflight. Compare ID, profile, phase and start time.

```bash
jq '{id,profile,phase,started_at,finished_at,changed_services}' .state/transaction.json
docker ps -a --filter label=com.docker.compose.project="$(jq -r '.bundle.compose.name' .state/active.json)" \
  --format '{{.Names}} {{.Status}}'
nvidia-smi --query-gpu=name,memory.used,memory.total --format=csv
```

## 7. Verify what is actually serving

For live verification set `wanted` to the requested active profile. For a save-only change use `wanted="$previous"`. Confirm runtime readiness and target identity separately. A healthy previous model can pass a readiness check after an automatic rollback.

```bash
wanted="$target"
runtime_cli check --profile "$wanted" | jq -e '{
  ready,active,profile,revision,deployed_revision,published:.publication.configuration,
  services:[.services[]|{model,healthy,context_tokens,gpu_names,vision_gpu_name,vision_device}]
} | select(.ready and .active and .revision == .deployed_revision)'
runtime_status | jq -c '{ready,profile,published:.publication.configuration,
  selectable:[.configurations.selectable[].profile]}'
```

Check the reported published profile on deployments using remote publication. For a precise process and memory check use the controller's installed probes. The table check matches the serving process's mapped file and memory lock and checks every page for residency. The SHA printed below identifies the pinned source. A request to independently rehash staged bytes needs the additional check in the local machine notes.

```bash
docker exec -i "$controller" python3 - "$wanted" <<'VERIFY_LIVE'
import json, sys
from pathlib import Path
from runtime import recipe
from runtime.controller import Controller
c = Controller()
b = c.load('active.json')['bundle']
assert b['profile'] == sys.argv[1] and b == c.desired()
assert c.serving(), 'Backend or router not ready'
print('Serving', b['profile'], b['config_sha256'])
for m in b['manifest']['services']:
    if 'recipe' not in m:
        print(m['service'], 'legacy backend, use its own inspection path')
        continue
    cfg = b['compose']['services'][m['service']]
    name, plan = m['container_name'], m['recipe']
    actual = json.loads(c.system.docker('exec', name, 'python3', '-I', '-c', recipe.PROBE, timeout=30))
    recipe.verify_process(plan, **actual)
    print(name, plan['quantization'], 'text', actual['cuda'], 'vision', actual.get('vision'),
          plan['vision_name'], 'split setting', plan['split'], 'context', m['context_tokens'])
    if m.get('require_ple_ram'):
        path = cfg['environment']['PLE_GGUF']
        pin, = [a for a in b['artifacts'] if a.get('target') == path]
        result = c.system.docker('exec', name, 'python3', '-I', '-c',
            Path('runtime/ple.py').read_text(), path, timeout=30)
        assert result == 'PLE locked'
        print(result, pin['bytes'], 'pinned SHA-256', pin['sha256'])
VERIFY_LIVE
```

For automatic stage order, report actual ordinals and physical names. Correlate `docker top CONTAINER -o pid,comm` with `nvidia-smi --query-compute-apps=pid,gpu_uuid,process_name,used_memory --format=csv` and the physical bus inventory. The vision process should be on the requested GPU. A split setting of `auto` does not give actual boundaries. Inspect just the layer-assignment lines from the current engine startup if needed.

For a live test, wait for idle slots and run a bounded, synthetic request per service. This example calls the backend directly, so verify the published route separately. Avoid printing user traffic or reasoning.

```bash
docker exec -i "$controller" python3 - "$wanted" <<'TEST_GENERATION'
import sys
from runtime.controller import Controller
c = Controller()
b = c.load('active.json')['bundle']
assert b['profile'] == sys.argv[1] and c.serving()
for name, cfg in b['compose']['services'].items():
    url = c.backend_url(cfg)
    slots = c.system.http(url + '/slots')
    assert slots and not any(s.get('is_processing') for s in slots), 'Busy, wait before probing'
    answer = c.system.http(url + '/v1/chat/completions', {
        'model':name, 'messages':[{'role':'user','content':'Reply with the number 23 plus 19. Digits only.'}],
        'max_tokens':384, 'temperature':0, 'stream':False}, timeout=120)
    text = answer['choices'][0]['message'].get('content') or ''
    print(name, 'nonempty', bool(text.strip()), 'expected answer', text.strip() == '42')
    assert text.strip()
TEST_GENERATION
```

For image input, send a small synthetic solid-color image and ask for its color. Check the returned content, both process assignments and the router's image capability. For a requested client-route test use the deployment's approved client with its existing authentication. Do not expose tokens. A short response and a reported one-million-token slot do not measure accuracy, latency or memory use at full occupancy.

## 8. Add a prepared model or engine

**Existing variant** — change only local data. **Missing variant** — identify the exact model and revision, verify the source against its manifest, and prepare the pack with the matching backend tooling. Raw downloads alone cannot launch a v2 recipe. Check available disk, host RAM, locked memory limits, GPU memory and the image's CUDA architectures. If assets or an engine feature are unavailable, identify the missing item and what can still be tested. Never silently substitute a different model, table precision, backend, context size or GPU.

1. Stage the registry. Study a working variant for the same family and adapter. Create a distinct library entry for a new model or a new variant key for the quant. Use a separate prepared workspace for different builds. Keep existing pinned files intact for rollback.
2. Match `quantization` to its key, and `engine` to a verified local image pin. Check `family`, `layers`, `catalog` revision and capabilities, `server` executable, tokenizer, pack, native files, projector and optional expert profile. Check all shards, including a standalone table that supplies a shard target. A variant can require a particular table slot even when other variants do not.
3. Complete the artifacts, derived inputs and any draft and table definitions using the [library reference](recipes.md#add-models-and-options-without-a-source-release). Keep weights, paths, credentials, backups and machine inventory out of Git. To fill missing sizes and hashes for reviewed files, run `recipe_cli pin --candidate "$candidate" | jq '{active,expected}'`. This hashes local bytes, which still need independent source verification. Existing pins are preserved.
4. To add a compatible engine, inspect the installed image ID and revision label. The new library pin inherits a supported adapter. Validate the real executable and argument builder. Use typed extensions only for flags already supported by that exact engine. Adding arbitrary flags to a recipe or relabeling the binary is unsafe. A new protocol, unsupported model family or incompatible backend can require adapter work.
5. Create or update the selected recipe and repeat preview, install and verification as appropriate. If any other selectable profile breaks, fix the staged library before registration. If Docker and the target engine cannot be exercised, report precisely which steps are unverified.

## 9. Recover and clean up

| Symptom | Action |
| --- | --- |
| File exists but picker entry is missing | Check the actual `profiles_dir`, matching filename and `id`, host ID, live registry membership, retirement or rename collisions and `/api/status`. Check whether the file is only in a stage, example or backup. |
| Unknown flag, quant mismatch, missing pack, stale file | Recheck the selected variant, engine and file hashes. Resolve asset mismatches at the source. Do not blindly replace good pins with hashes from unexpected files. |
| Preview changed or maintenance lock held | Re-read current state and wait for the owner. Rebase onto a fresh stage if the registry changed. Review new differences before using a new digest. Never clear a lock file to force progress. |
| GPU indexing or vision is wrong | Recheck UUIDs, bus order, inventory, roles, engine child ordinals and the actual process list. Free text capacity by restoring the designated vision card when applicable. |
| Loading, warm-up or out of VRAM | Check startup age, restart count, free memory and selected startup error lines. Watch for repeated exits. Permit the controller's recovery to run. For another trial consider manual layer counts, more VRAM reserve, smaller prefill chunks or fewer resident tokens if allowed. |
| Partial or unlocked table | Check the correct file, memlock, tmpfs size, memory and swap limits. Treat an unlocked required table as a failed launch. Do not weaken the requirement to claim success. |
| Failed apply or interrupted install | Check `transaction.json`, `active.json`, the current registry, the candidate directory, readiness and publication. A failed install normally puts the old directory back. An interrupted operation needs inspection. Follow [deployment recovery](deployment.md#service-restoration-the-host-never-rests-with-nothing-serving). |

**Undo a switch** with `runtime_cli gate --profile "$previous"` and `runtime_cli apply --profile "$previous"` when the old recipe still exists unchanged. Repeat step 7 with `wanted="$previous"` and compare the digest. Changes to offline aliases can change a catalog digest without changing the launch.

**Undo a registry edit** using the prior registry from the successful directory exchange. If necessary switch to a profile common to both registries first. Confirm the backup's revision and contents, preserve unrelated edits and the current active ID, and preview the rollback candidate. Use its newly reviewed digest with `recipe_cli install`. For a changed active recipe this may require a reload. Do not edit `active.json` or the transaction journal.

**Cleanup** — remove only your unused test stages after confirming their identities. Retain a known-good prior registry separately from disposable stages. Keep the migration backup and every asset referenced by active or recovery releases. When a successful install replaces the registry, move the previous directory to a unique name under `.state/profile-backups/` once you have verified the result. Copy a retained backup to a fresh candidate path before previewing a future rollback. To retire a selection read `runtime retire-profile` and its replacement rules. **Never use `runtime retire` to remove a single profile.** That action withdraws the machine from its routers.

## 10. Report the outcome

Give the picker ID, direct model ID, preserved client aliases, registration and activation status, what actually ran, the verification performed, assumptions, exceptions and the prior ID for switching back. Distinguish rendered, registered and live results. Include only machine details relevant to the user.

For implementation questions consult [the compiler and probes](../runtime/recipe.py), [candidate operations](../runtime/recipes.py), [the renderer](../runtime/config.py), [transitions and restoration](../runtime/controller.py), [memory checks](../runtime/ple.py), [recipe tests](../tests/test_recipes.py) and [recovery tests](../tests/test_restoration.py).
