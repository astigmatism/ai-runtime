"""A machine's own levers over the configurations it keeps: read its record, take one out of service.

`runtime registry` answers "which configurations does this machine offer" out of the record it keeps
beside their bodies, and `runtime retire-profile` performs the retirement there: the body leaves the
machine's own directory, the name leaves its own record, and the record gains the row that says what
replaced it. No source change is involved and no other machine is asked, which is the whole point -- the
updater reading a target revision, the status page listing a machine's share, and the refusal that names a
replacement all read this same record, so a retirement is in force the moment it is written and costs
another machine nothing at all.

A retirement edits the one file every selection path reads, so it takes the locks the switch and the
updater take, it refuses instead of repairing, and it puts the record and the body it deleted back if what
is left no longer validates. What it holds itself to is a statement about the launch: the configuration this
machine is running renders to the launch its receipt records, and the one field of that launch's published
document a retirement is *expected* to move is `catalog.offline_services` -- the service IDs of a
configuration taken out of service stop being IDs this machine offers, which is the act and not a drain. The
answer states that delta row by row, and the receipt of the running release is restamped so the machine is
left agreeing with itself. The record is the receipt of the act: it is where the machine states what it
offers, and a retirement is a fact about what it no longer offers, so there is no second log to keep in
step with it. See docs/deployment.md, "A machine's own configurations".
"""
from pathlib import Path

from .config import (PROFILES_VERSION, REGISTRY_FILE, available_profiles, configurations_for,
    default_profile, launch_differences, machine_registry, profile_body, profiles_home, read, render,
    require, unknown_profile)
from .recovery import stable_state
from .system import atomic_json, lock


def release_record(state):
    """The whole release a machine has recorded as serving, or nothing when it never served.

    `active.json` is a revision, an image, when it was applied, and the bundle it published. A retirement
    restates one field inside that bundle and hands every other field of the document back unchanged, so it
    reads the document and not just the bundle out of it: a receipt rewritten from the part of itself that
    was interesting is a receipt that has quietly dropped what it was written to say.
    """
    if state is None:
        return None
    path = Path(state) / 'active.json'
    return read(path) if path.is_file() else None


def active_release(state):
    """The bundle of the release a machine has recorded as serving, or nothing when it never served.

    A release is written as its `revision`, its `image`, and the `bundle` it published; the configuration it
    is running and the digest that launch renders to live *inside* that bundle, because they are facts of the
    launch and not of the record that points at it. A retirement has to know which launch is running to refuse
    to drain it, and has to be able to compare what that launch renders now against the digest its own receipt
    holds, so both are read from the place the updater, the restoration path and the status page read them.
    """
    return (release_record(state) or {}).get('bundle') or {}


def offline_rows(bundle):
    """{service id: the row that carries it} out of a rendered bundle's published catalog.

    `offline_services` is written one row per model and one alias list per row, because a model can be
    published by several names and a client holding any of them is entitled to be told it is offline. Read as
    service IDs, which is what a client sends and what a retirement takes away, the rows flatten without
    losing anything, and "which IDs left the list of what this machine offers but does not answer" is a
    set difference instead of a walk.
    """
    return {alias: row for row in (bundle.get('catalog') or {}).get('offline_services') or []
        for alias in row['aliases']}


def audit(config_dir, host, state=None):
    """What a machine states about its own configurations, read from where it states it.

    Everything here comes from the machine's own record and the bodies beside it, in the order the machine
    gave them, which is what makes the answer reviewable on the box instead of something a person has to
    ask a repository about. `available_profiles()` is the same call the status page and `runtime list` use,
    so a retirement cannot leave the audit and the listing disagreeing about what is offered.
    """
    home = profiles_home(config_dir, host)
    record = machine_registry(config_dir, host)
    offered = configurations_for(config_dir, host)
    summaries = {entry['profile']: entry for entry in available_profiles(config_dir, host)['selectable']}
    active = active_release(state)
    # Bodies the record does not offer are not leftovers: a configuration names the models it loads, and a
    # model it loads has a body of its own in the same directory. `machine_registry()` refuses anything
    # that is neither, so naming which configurations load each one is the whole of what this has to say.
    kept = sorted(path.stem for path in home.glob('*.json')
        if path.name != REGISTRY_FILE and path.stem not in set(record['selectable']))
    return {'home': str(home), 'record': str(home / REGISTRY_FILE), 'schema_version': PROFILES_VERSION,
        'offers': [{'profile': name, 'display_name': summaries[name]['display_name'],
            'service_ids': summaries[name]['service_ids'],
            'models': [model['model'] for model in summaries[name]['models']]} for name in offered],
        # A record is one machine's statement; a host asks, and a body built for another machine's cards is
        # refused rather than offered. Both facts are worth seeing at once, because the first is what is on
        # disk and the second is what an operator can actually select.
        'not_for_this_host': [name for name in record['selectable'] if name not in offered],
        'model_bodies': [{'body': name, 'loaded_by': [profile for profile in offered
            if name in (profile_body(config_dir, host, profile).get('models') or [])]} for name in kept],
        'renamed': record['renamed'], 'retired': record['retired'],
        'starts_on': default_profile(config_dir, host),
        'starts_on_stated': record['default'] is not None,
        'running': active.get('profile')}


def retire(config_dir, state, host, profile, replacement, and_models=False):
    """Take one of this machine's configurations out of service, on the machine that keeps it.

    The refusal cases are the point of the function. It refuses while the configuration is what the machine
    is running -- an operator switches first, and a retirement never drains a workload by surprise -- while
    maintenance is mid-flight, while the record would be left stating something nothing can select (a
    replacement the machine does not offer, a rename that promised this configuration's own backends, a
    configuration still loading it as a model), and while it would leave a model body in the machine's own
    directory that nothing offers and nothing loads unless the operator said that definition goes too. What
    it does accept it does in one step under both maintenance locks, and it puts every part of that step back
    if what remains no longer validates or if anything about the running launch moved.

    What it proves is about the launch, and that is a deliberate narrowing: the running configuration renders
    to the launch its receipt records, and the one field of the document that launch publishes is allowed to
    move, because `offline_services` is a statement about every configuration this machine offers. A
    configuration that publishes service IDs no other configuration publishes owns a row in all the others'
    catalogs, and taking it out of service is the act that removes that row. So the launch is held to
    equality, the catalog is held to a rule, the receipt of the running release is restamped to the bundle
    the machine renders now, and the answer says which IDs left and which document was restamped.
    """
    state = Path(state)
    require(host is not None, 'Retiring a configuration is an act on the machine that keeps it, and no '
        'machine is being asked: run this against a deployment, where .state/host.json says which machine '
        'this is and profiles_dir says where it keeps its configurations')
    home = profiles_home(config_dir, host)
    record = machine_registry(config_dir, host)
    require(home.is_relative_to(state), 'This machine keeps its configurations at ' + str(home) + ', outside '
        'the state directory at ' + str(state) + '. A retirement writes there, and the state directory is '
        'the part of a deployment the container is allowed to write in')
    require(profile in record['selectable'], unknown_profile(profile, config_dir, host))
    offered = configurations_for(config_dir, host)
    require(replacement in offered, 'This machine does not offer ' + replacement + ', so it cannot be what '
        + profile + ' is retired in favour of. Retiring a configuration leaves a refusal that names a '
        'replacement, and a refusal that names something nobody can select is a dead end.')
    require(profile != replacement, profile + ' cannot be retired in favour of itself')

    active = active_release(state)
    require(active.get('profile') != profile, profile + ' is what this machine is running now. Switch it '
        'off it first -- runtime apply --profile ' + replacement + ' -- and then retire ' + profile +
        '; a retirement that drained a serving workload to take a definition out of a directory would be '
        'the machine acting on the operator instead of the other way round')
    with lock(state / 'update.lock'), lock(state / 'runtime.lock'):
        stable_state(state, 'retiring a configuration')
        # A configuration id is also a model id, and a model body is what another configuration mounts. A
        # retirement deletes a body, so it refuses while a configuration the machine still offers loads it,
        # and it asks in the same pass over the bodies which ones it would leave nobody loading.
        loads = {name: profile_body(config_dir, host, name).get('models') or [] for name in offered}
        loaders = sorted(name for name in offered if name != profile and profile in loads[name])
        require(not loaders, profile + ' is a model ' + ', '.join(loaders) + ' loads. Retiring it deletes '
            'the definition those configurations mount, so take them out of service first, or restate them '
            'to load something else.')
        # A body in this directory is either a configuration the record offers or a model one of them loads,
        # and `machine_registry()` refuses anything else in it. That rule is right, and a retirement reaches
        # it: a configuration that loads a model no other configuration loads leaves that body behind, and the
        # rollback the rule triggers says nothing an operator can act on. So it is asked instead -- the
        # definition of a measured launch is not this revision's to delete on an analogy -- and the answer is
        # a flag, not a hand in a directory.
        loaded_by_the_rest = {model for name, models in loads.items() if name != profile for model in models}
        left_behind = sorted(model for model in loads[profile]
            if model != profile and model not in loaded_by_the_rest and (home / (model + '.json')).is_file())
        require(not left_behind or and_models, 'Retiring ' + profile + ' would leave ' + ', '.join(left_behind)
            + ' in ' + str(home) + ' with nothing offering it and nothing loading it, and a body a machine '
            'keeps in its own directory is either a configuration it offers or a model one of them loads. '
            'Either restate ' + (', '.join(left_behind)) + ' into a configuration that stays -- runtime '
            'registry lists what loads what -- or retire ' + profile + ' again with --and-models, which takes '
            + ', '.join(left_behind) + ' out of service with it. Nothing has been written.')
        # A rename promises the same backends under the name a client used to type. A retirement says the
        # backends are gone, which is why a retired name refuses instead of resolving. A rename pointing at
        # a configuration being retired is the two promises on the same row, so the row is the operator's
        # to move or drop -- this function does not guess which one was meant.
        renamed = sorted(old for old, new in record['renamed'].items() if new == profile)
        require(not renamed, 'This machine resolves ' + ', '.join(renamed) + ' to ' + profile + ' as a '
            'rename, and a rename promises the backends that configuration ran. ' + profile + ' is being '
            'retired, where the backends change; move those rows onto ' + replacement + ', or drop them, '
            'and retire ' + profile + ' again.')
        # A retired name is a pointer to a successor, so a successor's successor is the answer the row
        # exists to give: the rows pointing at the retiring configuration are carried onto its replacement.
        retired = {old: (replacement if new == profile else new) for old, new in record['retired'].items()}
        retired[profile] = replacement
        carried = sorted(old for old, new in record['retired'].items() if new == profile)
        default = replacement if record['default'] == profile else record['default']
        receipt, restamped = None, False
        active_before = None
        if active.get('profile'):
            # The receipt is compared before anything is written, and compared whole. A retirement is the
            # wrong moment to find out that the running launch no longer renders to what was published: that
            # is a drift the machine was already in, and a drift is settled on its own and not buried under a
            # record edit. It is a different fact from the one proved after the write, which is that this act
            # moved nothing that runs.
            active_before = render(config_dir, host, active['profile'])
            require(active_before['config_sha256'] == active.get('config_sha256'), 'What this machine has '
                'recorded as active no longer renders to the digest its receipt holds: '
                + str(active_before['config_sha256']) + ' now, ' + str(active.get('config_sha256'))
                + ' recorded. Settle that before retiring ' + profile + ', so a retirement is not what '
                'appears to have changed a running launch.')
            receipt = release_record(state)
        body = home / (profile + '.json')
        before = read(home / REGISTRY_FILE)
        kept_body = body.read_bytes()
        kept_models = {name: (home / (name + '.json')).read_bytes() for name in left_behind}
        after = {'schema_version': PROFILES_VERSION,
            'profiles': [name for name in record['selectable'] if name != profile],
            'renamed': record['renamed'], 'retired': retired}
        if default is not None:
            after['default_profile'] = default
        try:
            atomic_json(home / REGISTRY_FILE, after)
            body.unlink()
            for name in left_behind:
                (home / (name + '.json')).unlink()
            # What is left offered is validated as a whole: every remaining configuration is read through
            # the same path a selection goes through, so a record edit cannot leave a machine offering
            # something that no longer composes.
            for name in configurations_for(config_dir, host):
                render(config_dir, host, name)
            left, gained, publication = {}, [], 'nothing is recorded as running on this machine'
            restamped_to = None
            if active_before is not None:
                running = render(config_dir, host, active['profile'])
                # The proof, and it is a statement about the launch: nothing this machine still offers mounts
                # the body that was deleted, and both facts were refused above rather than assumed, so the
                # running configuration starts the same containers from the same weights on the same cards.
                # `config_sha256` covers the published document along with the launch, which is why this
                # compares the launch and not the receipt's whole digest -- and why a difference here is named
                # by field rather than by two digests.
                moved = launch_differences(active_before, running)
                require(not moved, 'Retiring ' + profile + ' would change what this machine is running: '
                    + active['profile'] + ' would launch something its receipt does not describe, because '
                    + ', '.join(moved) + ' moved. Only catalog.offline_services is allowed to move when a '
                    'configuration is taken out of service.')
                before_rows, after_rows = offline_rows(active_before), offline_rows(running)
                left = {alias: {'model': before_rows[alias]['model'], 'retired': profile}
                    for alias in sorted(set(before_rows) - set(after_rows))}
                gained = sorted(set(after_rows) - set(before_rows))
                if left or gained:
                    # The receipt states what this machine published, so it is left stating what it would
                    # publish now: `config_sha256` covers the whole bundle, and a retirement that moved the
                    # offline list moved it, which would otherwise leave a machine whose running release agrees
                    # with nothing -- no `runtime check`, update gate, restoration, or no-op re-apply able to
                    # compare its own receipt with what the machine renders. What this just proved is that
                    # nothing in that bundle but the offline list differs, so the bundle rendered now is this
                    # release, restamped.
                    if receipt is not None:
                        atomic_json(state / 'active.json', {**receipt, 'bundle': running})
                        restamped, restamped_to = True, running['config_sha256']
                    # And nobody has been told about this machine as it now stands, which is precisely the
                    # condition the loop that publishes already treats as news to tell. Clearing that record is
                    # what asks it, and asks nothing else: `retire-profile` still builds no controller, asks no
                    # backend and drains nothing, and the component that owns publication does the publishing,
                    # with its own health gating and its own backoff. `runtime publish` is the way to say it
                    # this minute instead.
                    publication = 'no publication record to clear'
                    if (state / 'publication.json').is_file():
                        (state / 'publication.json').unlink()
                        publication = 'cleared, so the loop that publishes will tell every router what this '\
                            'machine offers now'
                else:
                    publication = 'unchanged: the published catalog did not move'
        except Exception as error:
            atomic_json(home / REGISTRY_FILE, before)
            body.write_bytes(kept_body)
            for name, contents in kept_models.items():
                (home / (name + '.json')).write_bytes(contents)
            if restamped:
                atomic_json(state / 'active.json', receipt)
            deleted = ', '.join([profile + '.json'] + [name + '.json' for name in left_behind])
            receipt_back = ', and so is ' + str(state / 'active.json') if restamped else ''
            raise RuntimeError('Retiring ' + profile + ' is refused: ' + str(error) + '. ' + REGISTRY_FILE
                + ' and ' + deleted + ' are back where they were' + receipt_back + ', and this machine is '
                'still offering ' + ', '.join(configurations_for(config_dir, host))) from None
        # The answer is the audit of the machine as it now stands -- one vocabulary, so a listing read after a
        # retirement cannot disagree with the listing read before it -- with the act itself in its own field.
        # Naming the configuration retired and the table of retired names with the same key is how one of the
        # two quietly disappears, which is why the act is a thing of its own here. The service IDs that left
        # the published offline list sit beside `drain`, because "which IDs stopped being answerable, and they
        # stopped on purpose" is the fact an operator reads after this act, and `receipt` says which of the
        # machine's own documents were restamped to match it.
        audited = audit(config_dir, host, state)
        return {**audited, 'act': {'retired': profile, 'replacement': replacement,
            'carried_retirements': carried, 'default_followed_replacement': record['default'] == profile,
            'model_bodies': left_behind},
            'drain': 'none',
            # `moved` is the machine's own account of what the act did to the published list, and it says
            # `None` -- not `False` -- when nothing is recorded as running, because a machine with no
            # release has published no list to move. Each entry of `left` names the model whose row carried
            # the ID and the retirement that took it. `gained` is the other direction, and it is empty for a
            # retirement: an ID this machine declares offline can only stop being declared as configurations
            # go away, never start, because the service IDs of the running configuration are what they were.
            # It is computed and reported rather than assumed, because a difference taken one way is how a
            # rule quietly stops holding.
            'offline_services': {'moved': None if active_before is None else bool(left or gained),
                'left': left, 'gained': gained},
            'receipt': {'restamped': 'active.json' if restamped else None,
                'config_sha256': None if restamped_to is None else
                    {'was': active.get('config_sha256'), 'now': restamped_to},
                'publication': publication}}

