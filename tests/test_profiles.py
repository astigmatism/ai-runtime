"""A machine's own levers over the configurations it keeps, exercised on a machine.

`runtime registry` and `runtime retire-profile` are the two acts a machine takes over its own
configurations, and both of them live or die on files: the record beside the bodies, the body being taken
out of service, the receipt of what is running. So every case here is run against a deployment written to
a temporary directory -- a checkout half and a state half, the home named by the host's own settings --
because the interesting failures are not in the arithmetic of a dictionary. A retirement that deleted a
body a remaining configuration mounts, or left a record offering a name with nothing beside it, or left the
machine offering something that no longer composes, each shows up as a file in the wrong place.

The refusal cases get as much room as the success case, because a refusal is what protects a serving
workload and a rename an operator wrote years ago. The success case is checked the way an operator would
check it on the box: every configuration the machine still offers renders to what it rendered before, so
nothing was drained to take a definition out of a directory.

What "renders to what it rendered before" means is now a statement about the launch, and the difference
matters. `config_sha256` covers the whole bundle, published catalog included, and one field of that catalog
-- `offline_services` -- is a statement about every configuration this machine offers, so retiring the one
configuration that publishes a service ID of its own moves the digest of a launch that did not move at all.
The launch is held to equality and named by field when it moves; the published list is held to a rule, and
the machine restates its own receipt to match it. Both cases are here: the retirement that changes nothing
a client can ask for, and the one that lets go of an ID.
"""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import machine
from models import ARM as ARM_ID, CODING as CODING_ID
from runtime import profiles
from runtime.config import (PROFILES_VERSION, REGISTRY_FILE, available_profiles, configurations_for,
    default_profile, model_id, read, render, resolve_profile, unknown_profile)
from runtime.system import atomic_json

YARN = 'flash-next-strata-solo-thinking-recovery-cache-yarn'
YARN_REPLACEMENT = 'flash-next-strata-solo-thinking-recovery-cache'
RECOVERY = 'flash-next-strata-solo-thinking-recovery'
ROSALINA, DAISY = 'rosalina', 'daisy'
CODING = 'qwen27b-q8-pair'
CODING_Q6K = 'qwen27b-q6k-pair'
# The experiment: the row in service published under a service ID of its own, which makes it the first
# configuration of this fixture whose service IDs belong to no other row -- the one a retirement can let go
# of without touching a launch.
ARM = 'qwen27b-q8-pair-arm'
EVERYDAY = 'everyday'
TWO_CARD_SOLO = 'flash-next-strata-two-card-iq3-s'
TWO_CARD_QUIET = 'flash-next-strata-two-card-iq4-xs'


class MachineKeepingItsConfigurations(unittest.TestCase):
    def deployment(self, host_id=ROSALINA, **host_changes):
        """A machine on disk: the source it was built from, its state directory, and the home it states.

        Shaped like a real deployment -- `config/` beside `.state/`, the configuration bodies inside
        `.state/` because that is the part of a deployment the container is mounted to write in -- so a
        rule that only exists on disk is in the fixture instead of in a test's head.
        """
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        state = root / '.state'
        state.mkdir()
        shutil.copytree(machine.CONFIG, root / 'config')
        home = machine.home(state / 'profiles')
        host = machine.stating(machine.HOST, home, **({} if host_id is None else {'host_id': host_id}),
            **host_changes)
        atomic_json(state / 'host.json', host)
        return root / 'config', state, home, host

    def running(self, state, config, host, profile):
        """Say this machine is running that configuration, and mean it: write the release record a switch
        writes. `active.json` is a revision, an image, and the bundle it published -- the configuration and
        the digest it renders to live *inside* that bundle -- so that is where this puts them, and a
        retirement that read them from anywhere else would be reading a shape no machine writes."""
        bundle = render(config, host, profile)
        atomic_json(state / 'active.json', {'revision': 'b' * 40, 'image': 'local/ai-runtime:git-' + 'b' * 40,
            'applied_at': '2026-10-28T04:00:00Z', 'bundle': bundle})
        return bundle['config_sha256']

    def digests(self, config, host):
        return {name: render(config, host, name)['config_sha256'] for name in configurations_for(config, host)}

    def rendered(self, config, host):
        """Every configuration this machine offers, whole, as it renders at this moment."""
        return {name: render(config, host, name) for name in configurations_for(config, host)}

    def test_the_record_and_the_bodies_beside_it_are_what_the_audit_reports(self):
        config, state, home, host = self.deployment()
        audited = profiles.audit(config, host, state)
        record = machine.record(config, host)
        own = [name for name in record['selectable']
            if ROSALINA in read(machine.HOME / (name + '.json'))['hosts']]
        self.assertEqual(audited['home'], str(home))
        self.assertEqual(audited['record'], str(home / REGISTRY_FILE))
        self.assertEqual(audited['schema_version'], PROFILES_VERSION)
        # In the order the machine wrote them down, because that order is a decision: it is what the
        # machine starts on when it states no default, and the order a page or a listing walks its
        # configurations in. An audit that sorted them would be a listing of the household's.
        self.assertEqual([entry['profile'] for entry in audited['offers']], own)
        self.assertEqual(audited['not_for_this_host'], [name for name in record['selectable'] if name not in own],
            "the bodies of the other machine's configurations are in the record too, and an audit that "
            "pretended they were not would be a machine describing a household")
        listed = {entry['profile']: entry for entry in available_profiles(config, host)['selectable']}
        for entry in audited['offers']:
            with self.subTest(profile=entry['profile']):
                self.assertEqual(entry['display_name'], listed[entry['profile']]['display_name'])
                self.assertEqual(entry['service_ids'], listed[entry['profile']]['service_ids'])
                self.assertEqual(entry['models'], [model['model'] for model in
                    listed[entry['profile']]['models']])
        # A body the record does not offer is not a leftover to clean up. A configuration names the models
        # it loads, and those models have bodies here too, so the only thing this can honestly say about
        # each one is which configurations mount it -- which is also everything the record read insists on.
        self.assertEqual(audited['model_bodies'], [{'body': EVERYDAY, 'loaded_by': [name for name in
            record['selectable'] if EVERYDAY in read(home / (name + '.json'))['models']]}])
        self.assertEqual(audited['renamed'], record['renamed'])
        self.assertEqual(audited['retired'], record['retired'])
        self.assertEqual(audited['starts_on'], default_profile(config, host))
        self.assertFalse(audited['starts_on_stated'], 'this machine wrote no default, so its own first '
            'configuration is its default, and an audit that did not say which of the two it was would '
            'leave an operator guessing about a fact the machine has stated')
        self.assertIsNone(audited['running'], 'a machine that has never switched has nothing recorded as '
            'active, and the audit says nothing rather than naming its default as if it were serving')

    def test_a_machine_is_asked_about_its_own_configurations_and_not_the_households(self):
        config, state, home, host = self.deployment(host_id=DAISY, display_name='Daisy')
        audited = profiles.audit(config, host, state)
        daisy = [name for name in machine.record()['selectable']
            if DAISY in read(machine.HOME / (name + '.json'))['hosts']]
        self.assertEqual([entry['profile'] for entry in audited['offers']], daisy)
        # Both facts are on the record and both are worth seeing together: what the machine has written
        # down, and what an operator of this box can actually select out of it.
        self.assertEqual(audited['not_for_this_host'], [name for name in machine.record()['selectable']
            if name not in daisy])
        self.assertEqual(audited['model_bodies'], [{'body': EVERYDAY, 'loaded_by': []}],
            "Daisy offers no configuration that mounts the model this fixture's home keeps beside its "
            "record, and an audit that named a loader for it would be describing a machine it was not "
            "asked about")
        self.assertEqual(audited['starts_on'], daisy[0], 'a machine that runs none of the first '
            'configurations of its record starts on the first of its own')
        self.assertEqual(audited['renamed'], machine.record()['renamed'], 'a rename a machine never made '
            'is not this machine\'s to answer for, and a fixture that invented one would hide that')

    def test_the_audit_names_the_configuration_the_machine_is_running(self):
        config, state, home, host = self.deployment()
        self.running(state, config, host, CODING)
        self.assertEqual(profiles.audit(config, host, state)['running'], CODING)

    def test_a_retirement_refuses_when_the_running_launch_no_longer_renders_to_its_own_receipt(self):
        # The comparison a retirement makes is against the digest the machine published, held inside the
        # bundle its release record carries. A machine whose running launch has already drifted is a thing to
        # settle on its own, and a retirement that wrote its record over the drift would leave the machine
        # blaming the retirement for a launch that had already moved.
        config, state, home, host = self.deployment()
        active = self.running(state, config, host, CODING)
        drift = {**read(machine.HOME / (CODING + '.json')), 'context_tokens': 131072}
        atomic_json(home / (CODING + '.json'), drift)
        self.assertNotEqual(render(config, host, CODING)['config_sha256'], active,
            'the fixture is meant to move the running launch, and a fixture that did not would test nothing')
        record = read(home / REGISTRY_FILE)
        body = (home / (YARN + '.json')).read_bytes()
        with self.assertRaisesRegex(RuntimeError, 'no longer renders to the digest its receipt holds.*'
                'Settle that before retiring'):
            profiles.retire(config, state, host, YARN, YARN_REPLACEMENT)
        self.assertEqual(read(home / REGISTRY_FILE), record, 'the drift was the machine\'s to settle, not for '
            'this act to edit around')
        self.assertEqual((home / (YARN + '.json')).read_bytes(), body)
        self.assertIn(YARN, configurations_for(config, host))

    def test_a_machine_that_has_never_written_down_its_configurations_has_no_answer(self):
        config, state, home, host = self.deployment()
        (home / REGISTRY_FILE).unlink()
        for act, expected in ((lambda: profiles.audit(config, host, state), 'keeps no list of configurations'),
            (lambda: profiles.retire(config, state, host, YARN, YARN_REPLACEMENT),
                'keeps no list of configurations')):
            with self.subTest(act=act), self.assertRaisesRegex(RuntimeError, expected):
                act()
        self.assertTrue((home / (YARN + '.json')).exists())

    def test_a_retirement_takes_a_configuration_out_of_service_and_costs_the_running_launch_nothing(self):
        config, state, home, host = self.deployment()
        before = self.digests(config, host)
        offered = configurations_for(config, host)
        started_on = audited_starts_on(config, host)
        active = self.running(state, config, host, CODING)
        body = home / (YARN + '.json')
        kept_body = body.read_bytes()
        result = profiles.retire(config, state, host, YARN, YARN_REPLACEMENT)
        self.assertEqual(result['act'], {'retired': YARN, 'replacement': YARN_REPLACEMENT,
            'carried_retirements': [], 'default_followed_replacement': False, 'model_bodies': []},
            'this machine stated no '
            "default of its own and its first configuration is not the one being retired, so nothing had "
            "to move; nothing was retired into what was taken out of service, so no row had to be carried")
        self.assertEqual(result['running'], CODING)
        self.assertEqual(result['drain'], 'none')
        self.assertEqual(result['starts_on'], started_on, 'a retirement that had no default to move left '
            'the machine starting on what it said it started on')
        self.assertFalse(body.exists(), 'the body of a configuration taken out of service is not kept')
        after = read(home / REGISTRY_FILE)
        self.assertEqual(after['profiles'], [name for name in machine.record()['selectable'] if name != YARN])
        self.assertEqual(after['retired'][YARN], YARN_REPLACEMENT)
        self.assertEqual(after['renamed'], machine.record()['renamed'], 'a retirement is about the backends '
            'being taken out of service, not about the older names other configurations were given')
        # The name still refuses, and refuses by pointing at where a client can still go. That is the whole
        # difference between a retirement and a deletion, and it is in force the moment the record is written.
        refused = unknown_profile(YARN, config, host)
        self.assertIn('was retired', refused)
        self.assertIn(YARN_REPLACEMENT, refused)
        for act in ((lambda: render(config, host, YARN)),
            (lambda: profiles.retire(config, state, host, YARN, YARN_REPLACEMENT)),
            (lambda: render(config, host, resolve_profile(YARN, config, host)))):
            with self.subTest(act=act), self.assertRaisesRegex(RuntimeError, 'Unknown or retired configuration'):
                act()
        # And the proof an operator asks for on the box: every configuration this machine still offers
        # renders to what it rendered before, including the one that is serving. The record sits outside
        # what a launch renders, and nothing left mounted the body that was deleted -- both were refused
        # above, and this is what it looks like when they hold.
        remaining = self.digests(config, host)
        self.assertEqual(remaining, {name: sha for name, sha in before.items() if name != YARN})
        self.assertEqual(render(config, host, CODING)['config_sha256'], active)
        # The listing read out of the machine after the act is the listing it gave before, with the retired
        # configuration taken out of it, in the order the machine wrote the record: the names of other
        # machines a shared record carries are not this machine's to offer, and a listing that showed them
        # would be a machine describing a household.
        self.assertEqual([entry['profile'] for entry in profiles.audit(config, host, state)['offers']],
            [name for name in offered if name != YARN],
            'the listing an operator reads after a retirement is the record it just wrote')

    def test_a_retirement_lets_go_of_a_service_id_this_machine_offered_from_one_row_only(self):
        """The case the digest-equality proof could not see, and what replaced it.

        The arm of the Q8 pair is this fixture machine's one experiment: the same launch as the row in
        service, published under a service ID -- `arm` -- that no other configuration of this machine
        publishes. So while it is offered, every other configuration here carries a row saying `arm` is
        someone's ID and not this launch's, and taking the arm out of service is the act that removes that
        row. It moves the bundle the machine is running renders to, and it moves nothing that runs: the
        launch is held to equality, the published list is held to a rule, and the answer says which IDs
        left and which of the machine's own documents were restamped to agree with it.
        """
        config, state, home, host = self.deployment()
        before_all = self.rendered(config, host)
        active = self.running(state, config, host, CODING)
        atomic_json(state / 'publication.json', {'published_at': '2026-12-11T04:00:00Z',
            'runtime_revision': 'b' * 40, 'configuration': CODING,
            'sinks': [{'name': 'local', 'kind': 'file', 'written_at': '2026-12-11T04:00:00Z'}]})
        offered = {row['model']: row['aliases']
            for row in before_all[CODING]['catalog']['offline_services']}
        self.assertEqual(offered, {ARM_ID: ['arm']}, 'the arm is the one configuration here whose service '
            'IDs belong to no other row, which is what this retirement is about')
        result = profiles.retire(config, state, host, ARM, CODING)
        # The delta, beside the drain, per service ID: which IDs stopped being answerable, the row each one
        # travelled in, and the retirement that took it. This is the act, not a side effect of it.
        self.assertEqual(result['offline_services'], {'moved': True,
            'left': {'arm': {'model': ARM_ID, 'retired': ARM}}, 'gained': []})
        self.assertEqual(result['drain'], 'none', 'an ID leaving the list costs a launch nothing; the '
            'configuration that answered it was not the one running')
        self.assertEqual(result['act']['model_bodies'], [], 'the arm is its own model body, and the model '
            'it loads beside itself is the night resident a dozen configurations mount')
        after = self.rendered(config, host)
        # What the proof holds a retirement to, stated where a launch can be checked rather than in a
        # digest: for every configuration this machine still offers, everything the bundle says apart from
        # the offline list is byte-for-byte what it said before, and the whole-bundle digest moved because
        # the published catalog did. That is the difference between a receipt that has drifted and a
        # machine that has restated one field of what it offers.
        self.assertEqual({name: launch_of(bundle) for name, bundle in after.items()},
            {name: launch_of(bundle) for name, bundle in before_all.items() if name != ARM})
        self.assertNotEqual(after[CODING]['config_sha256'], active, 'the receipt moved with the published '
            'catalog, which is the whole reason the machine restates it instead of leaving it behind')
        self.assertEqual([row['model'] for row in after[CODING]['catalog']['offline_services']], [],
            'with the arm gone, this machine offers `arm` from nowhere: a client holding it is refused by '
            'name, and a router that asks is told the host does not offer it rather than that it is down')
        self.assertFalse((home / (ARM + '.json')).exists())
        self.assertEqual(read(home / REGISTRY_FILE)['retired'][ARM], CODING)
        # And the machine is left agreeing with itself. `active.json` is the receipt of the release that is
        # serving, and it now holds the bundle the machine publishes; every field of it that is not the
        # bundle -- the revision, the image, when it was applied -- is handed back exactly as it was read,
        # because a receipt rewritten from the part of itself that was interesting has stopped being a
        # receipt. Nothing here needed a hand edit, and `runtime check`, the update gate, a restoration and
        # a no-op re-apply all read the digest that was just restamped.
        recorded = read(state / 'active.json')
        self.assertEqual(recorded['bundle'], after[CODING])
        self.assertEqual({key: recorded[key] for key in ('revision', 'image', 'applied_at')},
            {'revision': 'b' * 40, 'image': 'local/ai-runtime:git-' + 'b' * 40,
                'applied_at': '2026-10-28T04:00:00Z'})
        self.assertEqual(result['receipt']['restamped'], 'active.json')
        self.assertEqual(result['receipt']['config_sha256'], {'was': active,
            'now': after[CODING]['config_sha256']})
        # Nobody has been told yet, and saying so is not this act's job: the publication record is cleared,
        # which is the condition the loop that publishes already treats as news to tell. `retire-profile`
        # still builds no controller and asks no backend anything; `runtime publish` remains the way to say
        # it this minute.
        self.assertFalse((state / 'publication.json').exists())
        self.assertIn('cleared', result['receipt']['publication'])

    def test_a_retirement_that_changed_nothing_published_leaves_the_receipt_and_the_record_alone(self):
        # The other half of the same rule, and the reason the restamp is not a blanket rewrite: a
        # configuration whose every service ID another configuration also publishes leaves the published
        # list where it was, so the receipt already states what the machine publishes and there is nothing
        # to clear. `drain: none` and an untouched machine, which is what the 2026-10-29 retirement on
        # Rosalina actually was.
        config, state, home, host = self.deployment()
        active = self.running(state, config, host, CODING)
        atomic_json(state / 'publication.json', {'published_at': '2026-10-29T04:00:00Z',
            'runtime_revision': 'b' * 40, 'configuration': CODING,
            'sinks': [{'name': 'local', 'kind': 'file', 'written_at': '2026-10-29T04:00:00Z'}]})
        result = profiles.retire(config, state, host, YARN, YARN_REPLACEMENT)
        self.assertEqual(result['offline_services'], {'moved': False, 'left': {}, 'gained': []})
        self.assertEqual(result['receipt'], {'restamped': None, 'config_sha256': None,
            'publication': 'unchanged: the published catalog did not move'})
        self.assertEqual(read(state / 'active.json')['bundle']['config_sha256'], active)
        self.assertTrue((state / 'publication.json').exists(), 'a machine that has told everyone what is '
            'serving, and has changed nothing a client can ask for, has nothing left to tell')

    def test_a_retirement_that_published_nothing_refuses_before_anything_is_recorded_as_running(self):
        # Nothing recorded as running is not the same as nothing changed: a machine with no release has
        # published no offline list to move, and the honest answer is `None` next to the delta rather than
        # a `False` that claims it checked.
        config, state, home, host = self.deployment()
        result = profiles.retire(config, state, host, ARM, CODING)
        self.assertEqual(result['offline_services'], {'moved': None, 'left': {}, 'gained': []})
        self.assertIsNone(result['receipt']['restamped'])
        self.assertIn('nothing is recorded as running', result['receipt']['publication'])
        self.assertFalse((state / 'active.json').exists(), 'the act does not write a release record for a '
            'machine that never had one')
        self.assertFalse((home / (ARM + '.json')).exists())
        self.assertEqual(read(home / REGISTRY_FILE)['retired'][ARM], CODING)

    def test_a_retirement_that_would_move_the_running_launch_refuses_and_puts_everything_back(self):
        # Neighbour of the drift refusal, and a different fact: the receipt agreed with the machine before
        # the write, so nothing was already drifted. What this fixture makes true after the write is that
        # the running configuration's launch moved -- which no honest retirement of a configuration nobody
        # else mounts can do today, and precisely the thing this act refuses rather than publishes.
        config, state, home, host = self.deployment()
        self.running(state, config, host, CODING)
        record, body = read(home / REGISTRY_FILE), (home / (ARM + '.json')).read_bytes()
        receipt = (state / 'active.json').read_bytes()
        real = profiles.render

        def moved(config_dir, target, profile):
            bundle = real(config_dir, target, profile)
            # The machine's own state chooses the lie, not a call counter: while the record still offers the
            # arm this is the render the drift check wants, and the moment it stops offering it the running
            # launch grows an environment variable -- a container started differently, and no amount of
            # "only the catalog moved" about it.
            if profile == CODING and ARM in configurations_for(config_dir, target):
                bundle['compose']['services'][CODING_ID].setdefault('environment', {})['LAYER_SPLIT'] = '0,0,0,0'
            return bundle

        with mock.patch.object(profiles, 'render', moved):
            with self.assertRaisesRegex(RuntimeError,
                    'Retiring ' + ARM + ' would change what this machine is running.*compose\.services\.'
                    + CODING_ID + ' moved.*Only catalog.offline_services is allowed to move'):
                profiles.retire(config, state, host, ARM, CODING)
        self.assertEqual(read(home / REGISTRY_FILE), record, 'the record was left edited by a refusal')
        self.assertEqual((home / (ARM + '.json')).read_bytes(), body, 'the body was left deleted')
        self.assertEqual((state / 'active.json').read_bytes(), receipt, 'a refusal never restamped the '
            'receipt, and never rewrote it either')
        self.assertIn(ARM, configurations_for(config, host))

    def test_a_retirement_refuses_before_writing_a_model_body_nobody_else_would_load(self):
        # A body in a machine's own directory is either a configuration its record offers or a model one of
        # them loads, and `machine_registry()` refuses anything else -- which is the right rule reached by
        # the wrong route when the thing that leaves it stranded is a retirement. The definition of a
        # measured launch is not this revision's to delete on an analogy, so the operator is asked, before
        # a byte is written, and the answer names both bodies and the lever.
        config, state, home, host = self.deployment()
        trial = machine.load_alone(home, ARM)
        self.running(state, config, host, CODING)  # ...after the body was added, or the receipt would be
        # the drifted one and the refusal this case is about would never be reached.
        record, receipt = read(home / REGISTRY_FILE), (state / 'active.json').read_bytes()
        bodies = {path.name: path.read_bytes() for path in home.glob('*.json')}
        with self.assertRaisesRegex(RuntimeError,
                'Retiring ' + ARM + ' would leave ' + trial + ' in .* with nothing offering it and nothing '
                'loading it.*runtime registry lists what loads what.*--and-models.*Nothing has been written'):
            profiles.retire(config, state, host, ARM, CODING)
        self.assertEqual({path.name: path.read_bytes() for path in home.glob('*.json')}, bodies,
            'a refusal that is meant to be before the write leaves no file, not even one it meant well by')
        self.assertEqual(read(home / REGISTRY_FILE), record)
        self.assertEqual((state / 'active.json').read_bytes(), receipt)

    def test_the_model_bodies_an_operator_named_go_with_the_configuration_and_say_so_in_the_answer(self):
        config, state, home, host = self.deployment()
        trial = machine.load_alone(home, ARM)
        self.running(state, config, host, CODING)
        trial_id = model_id(read(home / (trial + '.json')))
        result = profiles.retire(config, state, host, ARM, CODING, and_models=True)
        self.assertEqual(result['act']['model_bodies'], [trial])
        self.assertFalse((home / (trial + '.json')).exists())
        self.assertFalse((home / (ARM + '.json')).exists())
        # Both IDs leave the published list, and the answer says which row each travelled in: `arm` was the
        # arm's own service ID, `trial` the definition that was only ever loaded by the arm. A retirement
        # of one configuration took two service IDs out of what this machine offers, and every one of them
        # is named rather than discovered by a client.
        self.assertEqual(result['offline_services'], {'moved': True, 'left': {
            'arm': {'model': ARM_ID, 'retired': ARM}, 'trial': {'model': trial_id, 'retired': ARM}},
            'gained': []})
        # The directory reads again: no body without a configuration offering it or a configuration loading
        # it, which is the state a refusal exists to keep and `--and-models` exists to reach honestly.
        audited = profiles.audit(config, host, state)
        self.assertEqual([entry['body'] for entry in audited['model_bodies']], [EVERYDAY])
        self.assertNotIn(trial, [entry['profile'] for entry in audited['offers']])
        self.assertEqual(render(config, host, CODING)['catalog']['offline_services'], [])

    def test_a_retirement_that_cannot_write_its_own_receipt_puts_the_machine_back(self):
        config, state, home, host = self.deployment()
        self.running(state, config, host, CODING)
        record, body = read(home / REGISTRY_FILE), (home / (ARM + '.json')).read_bytes()
        receipt = (state / 'active.json').read_bytes()
        real = profiles.atomic_json

        def failing(path, document):
            if str(path).endswith('active.json'):
                raise OSError(28, 'No space left on device')
            return real(path, document)

        with mock.patch.object(profiles, 'atomic_json', failing):
            with self.assertRaisesRegex(RuntimeError, 'Retiring ' + ARM + ' is refused: .*No space left on '
                    'device.*back where they were.*still offering'):
                profiles.retire(config, state, host, ARM, CODING)
        # The record and the body come back; the receipt was never written, so there is nothing of its own
        # to undo -- which is the property `atomic_json` buys: a failed write leaves the file it names
        # holding what it held, and an undo that rewrote it would be an undo inventing a state.
        self.assertEqual(read(home / REGISTRY_FILE), record)
        self.assertEqual((home / (ARM + '.json')).read_bytes(), body)
        self.assertEqual((state / 'active.json').read_bytes(), receipt)

    def test_the_rows_that_pointed_at_a_retired_configuration_follow_it_to_its_successor(self):
        config, state, home, host = self.deployment()
        self.running(state, config, host, CODING)
        pointed_at = sorted(old for old, new in machine.record()['retired'].items() if new == RECOVERY)
        self.assertTrue(pointed_at, 'the fixture machine retired six configurations into this one')
        result = profiles.retire(config, state, host, RECOVERY, YARN_REPLACEMENT)
        self.assertEqual(result['act']['carried_retirements'], pointed_at)
        retired = read(home / REGISTRY_FILE)['retired']
        self.assertEqual([retired[old] for old in pointed_at], [YARN_REPLACEMENT] * len(pointed_at))
        self.assertEqual(retired[RECOVERY], YARN_REPLACEMENT)
        self.assertFalse((home / (RECOVERY + '.json')).exists())
        # A name retired twice answers with the configuration that exists now, which is what carrying a
        # row onto a successor is for: these were retired into a configuration this machine has now
        # retired in its own turn, and an operator typing the old habit gets one answer, not a chain.
        for old in pointed_at:
            with self.subTest(name=old):
                self.assertIn('was retired; select ' + YARN_REPLACEMENT, unknown_profile(old, config, host))

    def test_a_stated_default_follows_the_configuration_it_was_a_default_of(self):
        config, state, home, host = self.deployment()
        atomic_json(home / REGISTRY_FILE, {**read(home / REGISTRY_FILE), 'default_profile': YARN})
        self.running(state, config, host, CODING)
        result = profiles.retire(config, state, host, YARN, YARN_REPLACEMENT)
        self.assertTrue(result['act']['default_followed_replacement'])
        self.assertEqual(result['act']['retired'], YARN)
        self.assertEqual(result['starts_on'], YARN_REPLACEMENT)
        self.assertTrue(result['starts_on_stated'], 'the audit facts of the answer are the machine as it '
            'now stands, so an operator reads the same shape out of a retirement as out of a listing')
        self.assertEqual(default_profile(config, host), YARN_REPLACEMENT, 'a machine that said it starts on '
            'a configuration it has just taken out of service has to say what it starts on now, and '
            'guessing the next one over would be this revision deciding a machine\'s business for it')

    def test_every_way_a_retirement_refuses_before_it_writes_anything(self):
        cases = [
            ('while the machine is running it', YARN, lambda *m: None, YARN, YARN_REPLACEMENT,
                'what this machine is running now.*Switch it off it first', True),
            ('in favour of itself', None, lambda *m: None, YARN, YARN, 'retired in favour of itself', True),
            ('for a name this machine does not offer', None, lambda *m: None, YARN, 'daytime',
                'does not offer.*dead end', True),
            ('for a configuration nobody can select', None, lambda *m: None, YARN, 'flash-next-strata-solo',
                'does not offer.*dead end', True),
            ('a configuration this machine has never offered', None, lambda *m: None, 'flash-next-strata-solo',
                YARN_REPLACEMENT, 'Unknown or retired configuration', False),
            # A configuration id is also a model id, and the model body is what other configurations mount.
            # Retiring a configuration that is mounted by what the machine still offers deletes a mount.
            ('while configurations it still offers load it as a model', None,
                lambda c, h, hm: atomic_json(hm / REGISTRY_FILE,
                    {**read(hm / REGISTRY_FILE), 'profiles': read(hm / REGISTRY_FILE)['profiles'] + [EVERYDAY]}),
                EVERYDAY, YARN_REPLACEMENT, 'is a model.*loads.*take them out of service first', False),
            # A rename promises the same backends under the name a client used to type; a retirement says
            # the backends are gone. The two promises cannot share one row, and which was meant is the
            # operator's call to make, so the rows are left where they are.
            ('while a rename promises this configuration its own backends', None, lambda *m: None, CODING,
                CODING_Q6K, 'resolves qwen27b-q8-with-nighttime.*as a rename.*move those rows', True),
            ('while a record offers it and no body is beside it', None,
                lambda c, h, hm: (hm / (RECOVERY + '.json')).unlink(), RECOVERY, YARN_REPLACEMENT,
                'is not there.*a decision nothing can launch', False),
        ]
        for label, active, mutate, profile, replacement, expected, left_selectable in cases:
            with self.subTest(case=label):
                config, state, home, host = self.deployment()
                body = (home / (YARN + '.json')).read_bytes()
                if active: self.running(state, config, host, active)
                mutate(config, host, home)
                # The listing a refusal has to leave behind is the one the machine was giving at the moment
                # it was asked; asked for it, rather than assumed from the record, because the point of these
                # cases is that the machine's own answer did not change.
                offered_before = configurations_for(config, host) if left_selectable else None
                rendered_before = self.digests(config, host) if left_selectable else None
                # Snapshot after the case has been arranged: what a refusal has to leave behind is what the
                # machine was saying at the moment it was asked to retire something.
                record = read(home / REGISTRY_FILE)
                with self.assertRaisesRegex(RuntimeError, expected):
                    profiles.retire(config, state, host, profile, replacement)
                self.assertEqual(read(home / REGISTRY_FILE), record, label + ': the refusal left the record edited')
                self.assertEqual((home / (YARN + '.json')).read_bytes(), body, label + ': the refusal left '
                    'a body moved')
                # A refusal is only safe if the machine is still offering what it was offering, in the same
                # order, and the configuration the operator meant to retire is still there to be retired.
                if left_selectable:
                    self.assertEqual(configurations_for(config, host), offered_before,
                        label + ': the refusal left the machine offering something else')
                    self.assertEqual(self.digests(config, host), rendered_before,
                        label + ': the refusal left a configuration rendering differently')

    def test_a_retirement_refuses_while_maintenance_is_mid_flight(self):
        config, state, home, host = self.deployment()
        self.running(state, config, host, CODING)
        for name, body, expected in (
            ('update-job.json', {'phase': 'draining'}, 'Finish or recover maintenance before retiring.*update-job'),
            ('restoration.json', {'started_at': 'now'}, 'A restoration is bringing the service back'),
            ('router-maintenance.json', {'reserved': True}, 'Router maintenance is reserved')):
            with self.subTest(maintenance=name):
                atomic_json(state / name, body)
                with self.assertRaisesRegex(RuntimeError, expected):
                    profiles.retire(config, state, host, YARN, YARN_REPLACEMENT)
                (state / name).unlink()
        self.assertTrue((home / (YARN + '.json')).exists(), 'a refusal while maintenance was mid-flight '
            'left the machine offering what it offered, which is the only safe thing for it to do')

    def test_a_retirement_that_leaves_behind_a_body_it_cannot_render_puts_everything_back(self):
        # The damage is in a body this retirement does not touch, and it is only visible once the record is
        # rewritten: what a machine guarantees after taking a configuration out of service is that what it
        # still offers it can still launch. Nothing had been recorded as active here, which is the case
        # where the check that catches it is the one that runs after the write.
        config, state, home, host = self.deployment()
        before = read(home / REGISTRY_FILE)
        before_digests = self.digests(config, host)
        kept_body = (home / (YARN + '.json')).read_bytes()
        damaged = home / (TWO_CARD_SOLO + '.json')
        atomic_json(damaged, {**read(damaged), 'engine': 'an-engine-this-machine-has-never-had'})
        with self.assertRaisesRegex(RuntimeError, 'Retiring ' + YARN + ' is refused: ' + TWO_CARD_SOLO +
                ': unknown engine an-engine-this-machine-has-never-had.*back where they were.*still offering'):
            profiles.retire(config, state, host, YARN, YARN_REPLACEMENT)
        self.assertEqual(read(home / REGISTRY_FILE), before, 'the record was left edited by a failure')
        self.assertEqual((home / (YARN + '.json')).read_bytes(), kept_body, 'the body was left deleted')
        # The damage is still in place here, and it is a file the machine wrote, so the answer about it names
        # the body and the engine the body names. A KeyError out of a renderer would name neither, and an
        # operator reading a refusal on their own machine is the whole reason a body is a machine's file.
        with self.assertRaisesRegex(RuntimeError, TWO_CARD_SOLO + ': unknown engine '
                'an-engine-this-machine-has-never-had'):
            render(config, host, CODING)
        atomic_json(damaged, read(machine.HOME / (TWO_CARD_SOLO + '.json')))
        self.assertEqual(self.digests(config, host), before_digests, 'with the machine\'s own file put back '
            'to rights, the machine after a refused retirement is the machine before it was asked, launch '
            'for launch')

    def test_a_retirement_is_an_act_on_the_machine_that_keeps_its_configurations(self):
        config, state, home, host = self.deployment()
        with self.assertRaisesRegex(RuntimeError, 'no machine is being asked'):
            profiles.retire(config, state, None, YARN, YARN_REPLACEMENT)
        # An audit of no machine is the same question with no machine to answer it, and it refuses the way
        # every other surface does when a checkout is asked what configurations exist.
        with self.assertRaisesRegex(RuntimeError, 'keeps no list of configurations'):
            profiles.audit(config, None, state)
        # The container is mounted to write in its state directory and nowhere else, so a home outside it
        # is refused where the act begins, rather than half written and found unwritable.
        outside = machine.stating(host, config.parent / 'machine-profiles')
        shutil.copytree(home, Path(outside['profiles_dir']))
        atomic_json(state / 'host.json', outside)
        with self.assertRaisesRegex(RuntimeError, 'outside the state directory.*the part of a deployment '
            'the container is allowed to write in'):
            profiles.retire(config, state, outside, YARN, YARN_REPLACEMENT)
        self.assertEqual(read(home / REGISTRY_FILE), read(machine.HOME / REGISTRY_FILE))

    def test_the_two_homes_of_one_checkout_answer_for_themselves(self):
        # `retire-profile` writes where the host it was given says its home is, which is the whole point of
        # the machine owning its own configurations: two machines in one checkout, one retirement, and the
        # other one has not been asked about anything and does not know it happened.
        config, state, home, host = self.deployment()
        second = config.parent / 'second-machine'
        second_home = machine.home(second)
        atomic_json(state / 'second-host.json', machine.stating(host, second_home, host_id=DAISY,
            display_name='Daisy'))
        self.running(state, config, host, CODING)
        profiles.retire(config, state, host, YARN, YARN_REPLACEMENT)
        self.assertFalse((home / (YARN + '.json')).exists(), 'the machine being acted on kept its own body')
        self.assertTrue((second_home / (YARN + '.json')).exists(), 'a retirement is written in the home of '
            'the machine being acted on, and this one was copied from the same fixture home')
        second_host = read(state / 'second-host.json')
        with self.assertRaisesRegex(RuntimeError, 'outside the state directory'):
            profiles.retire(config, state, second_host, YARN, YARN_REPLACEMENT)
        self.assertEqual([entry['profile'] for entry in profiles.audit(config, second_host, state)['offers']],
            [name for name in machine.record()['selectable'] if DAISY in
                read(machine.HOME / (name + '.json'))['hosts']])


def audited_starts_on(config, host):
    """What the machine says it starts on, read the way the audit reads it.

    A retirement that changed nothing about the default has to answer with the same default the machine
    gave before it was asked, so the expectation is the machine's own answer and not a name written here.
    """
    return profiles.audit(config, host)['starts_on']


def launch_of(bundle):
    """Everything a bundle says apart from the list of service IDs nothing here answers.

    The containers, their arguments, mounts, images and reserved cards, the manifest, what the models are
    called: this is what a retirement may not move, and stating the projection -- rather than comparing two
    digests and waving at the difference -- is what keeps the test honest about what it proved. It reaches
    the same place `runtime.config.launch_sha256` does by taking the one field out instead of calling the
    function that does it, which is the point: a test that borrowed the rule would only restate it.
    """
    return {key: ({k: v for k, v in value.items() if k != 'offline_services'} if key == 'catalog' else value)
        for key, value in bundle.items() if key != 'config_sha256'}


if __name__ == '__main__':
    unittest.main()
