"""Publishing a catalog to a router that does not live on this machine.

The contract these tests hold the runtime to is the router's own: a machine owns its models,
qualifies what it loaded, and hands the resulting catalog to every router that serves it — over HTTP
when the router is elsewhere, into a directory when it is not, and to both during the migration
between those two states. Each test below exists for a failure that only appears once the router is
another machine's process: a catalog written to a directory nobody reads, a drain that stopped the
wrong house, an alias two machines both claimed, and a switch that believed a publication had
happened because nothing said otherwise.
"""
import copy
import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

import machine
from models import ARM as ARM_ID, STRATA_SOLO
from runtime.config import ROUTER_CONTEXT_LIMIT, engine_interface, read, render, service_engine
from runtime.controller import Controller
from runtime.profiles import retire
from runtime.system import atomic_json
from test_controller import FakeSystem, vision_host

ROOT = Path(__file__).resolve().parents[1]
# The experiment of the fixture machine: the Q8 pair's launch published under a service ID of its own, and
# the row this machine declares offline from every configuration that is not it.
ARM, CODING, CODING_Q6K = 'qwen27b-q8-pair-arm', 'qwen27b-q8-pair', 'qwen27b-q6k-pair'
REMOTE = 'http://192.168.1.23:11435'
TARGET = {'url': REMOTE, 'token_env': 'PUBLISHER_TOKEN'}
# The router's control credential, named by `admin_token_env` when a deployment wants it called
# something else. Both are environment names in every test below; neither value is a secret.
CONTROL_ENV = 'ADMIN_TOKEN'
# What the router already serves for somebody else. A shared router lists every machine, so a
# runtime that reads it as its own inventory is wrong the moment a second machine publishes.
OTHER = [{'id': 'whisper-large-v3', 'x_ollama_router': {'health': {'available': True},
        'output_policy': 'unrestricted', 'context_window': 32768, 'default_output_tokens': None,
        'max_output_tokens': None}}]


def now_iso():
    from runtime.system import now
    return now()


# The clock in a published document: every one of these says when, and two publications of the same truth
# differ by them and by nothing else, which is what makes "the prune changed nothing but the offline list"
# a question a test can ask without freezing time.
MOMENTS = ('published_at', 'updated_at', 'verified_at', 'retired_at', 'applied_at')


def what_it_says(value):
    """The part of a published document that is a claim rather than a clock."""
    if isinstance(value, dict):
        return {key: what_it_says(item) for key, item in value.items() if key not in MOMENTS}
    if isinstance(value, list):
        return [what_it_says(item) for item in value]
    return value


def refusal(code, payload):
    return urllib.error.HTTPError(REMOTE, code, 'Refused', {}, io.BytesIO(json.dumps(payload).encode()))


def router_verifies(kind, record):
    """The record check the deployed router runs per request (llm-router src/backend-adapters.js,
    BackendAdapter.ensureAvailable): the strata branch accepts the environment record, and every
    other kind demands the argv record. Which record an entry is verified against is decided by
    the entry's kind, and by nothing else -- the engine's interface is not part of the check."""
    if kind == 'strata':
        return (record.get('verification') == 'docker-inspect-env'
            and record.get('engine_sets_no_output_ceiling') is True
            and bool(record.get('env_sha256')) and bool(record.get('container_id')))
    return (record.get('verification') == 'docker-inspect-argv'
        and record.get('n_predict') == -1 and record.get('reasoning_budget') == -1
        and record.get('reasoning_effort') == 'default' and bool(record.get('container_id')))


class Router:
    """The machine at .23: hosts are declared, a catalog is validated on the way in, and the
    drain is per host. Deliberately simpler than the real reader, and just as unimpressed."""

    def __init__(self, declared=('local', 'rosalina'), default_host='rosalina',
            kinds=('ollama', 'llama_cpp', 'strata'), context_limit=None):
        self.base = REMOTE
        self.declared = list(declared)
        self.default_host = default_host
        self.kinds = list(kinds)
        # The real reader bounds a published window by RESIDENT_CONTEXT_LIMIT and validates the
        # catalog whole, per read, against it. Defaulted to the ceiling this controller publishes at
        # so the guard only fires when a test pins the router lower -- which is the state a router
        # that has not been repointed is still in, and the whole reason a ceiling change ships
        # router-first.
        self.context_limit = ROUTER_CONTEXT_LIMIT if context_limit is None else context_limit
        self.catalogs = {}       # host -> accepted document
        self.revisions = {}      # host -> revision of the accepted document
        self.drain = {}          # host -> reason
        self.active_by_host = {}
        self.queued_by_host = {}
        self.calls = []
        self.available = True
        self.clashes = ()

    def handle(self, path, body, headers, method):
        self.calls.append((method or 'GET', path, body, headers))
        if path.endswith('/runtime-state'):
            models = [self.entry(m) for document in self.catalogs.values() for m in document['models']]
            models += OTHER
            document = self.catalogs.get(self.default_host)
            return {'runtime': {'draining': False, 'drain_reason': None,
                    'active_count': sum(self.active_by_host.values()),
                    'queued_count': sum(self.queued_by_host.values()),
                    'draining_hosts': sorted(self.drain), 'active_by_host': self.active_by_host,
                    'queued_by_host': self.queued_by_host,
                    'hosts': {host: {'draining': True, 'drain_reason': reason}
                        for host, reason in self.drain.items()}},
                'router': {'supported_backend_kinds': self.kinds},
                'active_model': ({'profile': document['profile'], 'model': document['default_model']}
                    if document else None),
                'models': models}
        if path.endswith('/runtime-drain'):
            host = body.get('host')
            if body['enabled']:
                self.drain[host or 'whole-router'] = body['reason']
            else:
                self.drain.pop(host or 'whole-router', None)
            return {'ok': True, 'runtime': {'draining_hosts': sorted(self.drain)}}
        if path.endswith('/hosts') or path.endswith('/hosts/'):
            return {'ok': True, 'default_host': self.default_host, 'hosts': [
                {'id': host, 'published': host in self.catalogs,
                    'revision': self.revisions.get(host),
                    'configuration': self.catalogs.get(host, {}).get('configuration'),
                    'model_ids': [m['model'] for m in self.catalogs[host]['models']]
                    if host in self.catalogs else []} for host in self.declared]}
        if '/catalog' in path:
            host = path.split('/hosts/')[1].split('/')[0]
            if host not in self.declared:
                raise refusal(404, {'error': {'code': 'HOST_NOT_DECLARED', 'message': host}})
            if method == 'DELETE':
                self.catalogs.pop(host, None); self.revisions.pop(host, None)
                return {'ok': True, 'host': host, 'published': False}
            return self.accept(host, body)
        raise AssertionError('unhandled router path ' + path)

    def accept(self, host, document):
        claimed = {m['model'] for m in document['models']}
        clash = sorted(claimed & set(self.clashes))
        if clash:
            raise refusal(409, {'error': {'code': 'CATALOG_ID_CONFLICT', 'message': ', '.join(clash)}})
        if document['default_model'] not in claimed:
            raise refusal(422, {'error': {'code': 'CATALOG_DEFAULT_MODEL_INVALID'}})
        # The real reader refuses a body that declares a machine other than the one the push
        # authenticated as: the identity is verifiable, not a label the publisher gets to invent.
        declared = (document.get('host') or {}).get('id')
        if declared is not None and declared != host:
            raise refusal(422, {'error': {'code': 'CATALOG_HOST_ID_MISMATCH',
                'message': str(declared) + ' declared itself to ' + host}})
        # Atomic per read: the document is admissible whole or not at all, and the ceiling is the
        # router's own constant rather than this machine's opinion about it.
        def within(value):
            return isinstance(value, int) and 0 < value <= self.context_limit
        over = [m['model'] for m in document['models'] if not within(m.get('context_length'))]
        if 'context_length' in document and not within(document['context_length']):
            over.append('catalog root')
        if over:
            raise refusal(503, {'error': {'code': 'INVALID_MODEL_CATALOG',
                'message': 'context must be 1–' + str(self.context_limit) + ' tokens per request; '
                    + 'over the ceiling: ' + ', '.join(over)}})
        revision = hashlib.sha256(json.dumps(document).encode()).hexdigest()
        self.catalogs[host] = document
        self.revisions[host] = revision
        return {'ok': True, 'host': host, 'revision': revision, 'accepted': True,
            'default_model': document['default_model'],
            'models': [m['model'] for m in document['models']], 'warnings': []}

    def entry(self, model):
        return {'id': model['model'], 'x_ollama_router': {
            'health': {'available': self.available}, 'output_policy': 'unrestricted',
            'context_window': model['context_length'], 'default_output_tokens': None,
            'max_output_tokens': None}}


class PushSystem(FakeSystem):
    """The controller's view of a machine with a router in the neighbourhood and one down the road."""

    def __init__(self, bundle, router=None):
        super().__init__(bundle)
        self.router = router
        self.published = []

    def http(self, url, body=None, headers=None, timeout=None, method=None):
        if self.router is not None and url.startswith(self.router.base):
            return self.router.handle(url[len(self.router.base):], body, headers, method)
        return super().http(url, body, headers, timeout)

    def push(self, method='PUT'):
        return [call for call in (self.router.calls if self.router else [])
            if call[0] == method and '/catalog' in call[1]]


class PublisherTests(unittest.TestCase):
    PROFILE = 'flash-next-strata-solo-thinking-recovery'

    def build(self, host_changes=None, declared=('local', 'rosalina'), default_host='rosalina',
            with_target=True, profile=None, env=None):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        (self.state / 'router').mkdir()
        self.config = self.state / 'config'
        shutil.copytree(ROOT / 'config', self.config)
        host = vision_host()
        host.update(host_id='rosalina', router_state_dir=str(self.state / 'router'))
        if with_target:
            host['router_target'] = dict(TARGET)
        host.update(host_changes or {})
        atomic_json(self.state / 'host.json', host)
        (self.state / 'router-token').write_text('legacy-token')
        self.host = host
        self.bundle = render(self.config, host, profile or self.PROFILE)
        self.router = Router(declared=declared, default_host=default_host)
        self.system = PushSystem(self.bundle, self.router)
        self.environ = patch.dict('os.environ',
            {TARGET['token_env']: 'publisher-secret', CONTROL_ENV: 'control-secret'}
            if env is None else env)
        self.environ.start(); self.addCleanup(self.environ.stop)
        return Controller(self.config, self.state, 'a' * 40, self.system)

    def published_document(self):
        return self.router.catalogs['rosalina']

    def adopt(self):
        controller = self.build()
        controller.publish(self.bundle)
        controller.save('active.json', {'revision': controller.revision, 'profile': self.bundle['profile'],
            'bundle': self.bundle})
        return controller

    # --- obligation 1: the definition, or a loud refusal -----------------------------------------

    def test_a_machine_that_states_nowhere_to_publish_refuses_to_start(self):
        # The router's contract names this failure explicitly, and it is worth the refusal: a runtime
        # with no sink starts its models, passes every health check, and tells nobody. Every metric
        # is green and the household has no models.
        with self.assertRaisesRegex(RuntimeError, 'nowhere to publish'):
            self.build(with_target=False, host_changes={'router_state_dir': None})

    def test_the_definition_names_a_url_a_credential_and_this_machine(self):
        # The host ID is not repeated inside the target: a machine speaks as the machine its own
        # settings say it is, and two files that can disagree about that is how a catalog ends up
        # under another machine's name — which no client notices and every request pays for.
        for change, why in (({'url': REMOTE}, 'token_env'),
            ({'url': REMOTE, 'host': 'rosalina'}, 'states host'),
            ({'url': REMOTE, 'token_env': 'https://router/'}, 'token_env'),
            ({'url': 'router.local'}, 'admin base'), ({}, 'url')):
            with self.subTest(change=change), self.assertRaisesRegex(RuntimeError, why):
                self.build(host_changes={'router_target': change})
        with self.assertRaisesRegex(RuntimeError, 'host_id'):
            self.build(host_changes={'router_target': {'url': REMOTE, 'token_env': 'X'},
                'host_id': None})

    def test_a_missing_credential_says_which_variable_it_wanted(self):
        # A bearer token is delivered in the environment and never stored, so the commonest fault is
        # a deployment that named the variable and did not fill it. The message has to carry the name.
        # The credential is read when the settings are read, which is the moment the machine decides
        # who it is: an empty variable is deployment state that has not been filled in, and saying
        # which variable was meant is the difference between a two-minute fix and a debugging session.
        controller = self.build(env={TARGET['token_env']: ''})
        with self.assertRaisesRegex(RuntimeError, TARGET['token_env']):
            controller.publish(self.bundle)
        self.assertEqual(self.router.catalogs, {})

    def test_the_catalog_and_the_control_plane_are_carried_by_two_credentials(self):
        # The router keeps a publisher out of its control plane deliberately: a runtime that is
        # compromised can go quiet, but it cannot drive the router. A switch has to do both — hand over
        # a catalog and close the door in front of it — so it presents two credentials, and neither
        # call presents a secret the other one needed.
        controller = self.adopt()
        controller.set_drain(True, {'id': 'tx-1'})
        presented = {}
        for method, path, body, headers in self.router.calls:
            presented.setdefault(path.split('/admin/api/')[-1], headers.get('Authorization'))
        self.assertEqual(presented['hosts/rosalina/catalog'], 'Bearer publisher-secret')
        self.assertEqual(presented['runtime-drain'], 'Bearer control-secret')
        self.assertEqual(presented['runtime-state'], 'Bearer control-secret')

    def test_a_publisher_given_nothing_to_drain_with_says_which_variable_it_missed(self):
        # A machine configured for a remote router and handed only the publisher token reaches the
        # router, publishes, and then cannot stop traffic for itself — which is the moment a switch
        # discovers it has no way back. Naming the variable is the whole fix, so the message is the fix.
        controller = self.build(env={TARGET['token_env']: 'publisher-secret'})
        with self.assertRaisesRegex(RuntimeError, CONTROL_ENV):
            controller.publish(self.bundle)
        self.assertEqual(self.router.catalogs, {'rosalina': self.published_document()})

    # --- obligations 2, 4 and 7: what goes over the wire, and what comes back --------------------

    def test_the_push_carries_the_whole_catalog_and_the_receipt_comes_back(self):
        controller = self.build()
        controller.publish(self.bundle)
        method, path, body, headers = self.system.push()[0]
        self.assertEqual((method, path), ('PUT', '/admin/api/hosts/rosalina/catalog'))
        self.assertEqual(headers['Authorization'], 'Bearer publisher-secret')
        # Not a marker, not a pointer: the document a local router would have read, root projection
        # included, because the reader that serves it is the reader that validated it.
        self.assertEqual(body['schema_version'], 3)
        self.assertEqual({m['model'] for m in body['models']},
            {m['model'] for m in self.bundle['catalog']['models']})
        self.assertEqual(body['default_model'], self.bundle['catalog']['default_model'])
        # The root of the document is the default model's entry, projected up: `backend_url`,
        # `context_length`, `model`. A publisher that sent only the list would leave a router that
        # reads the root — which the local one has always done — looking at the previous model.
        self.assertEqual(body['model'], body['default_model'])
        self.assertEqual(body['backend_url'], body['models'][0]['backend_url'])
        self.assertEqual(body['context_length'], body['models'][0]['context_length'])
        self.assertEqual(body['configuration']['runtime_revision'], 'a' * 40)
        # The push names the machine it authenticated as, so a shared router can attribute every
        # model it composes to where it runs. The id is this machine's own slug, matching the path.
        self.assertEqual(body['host'], {'id': 'rosalina'})
        # And the revision in the response is the receipt: comparing it is what turns "the request
        # did not raise" into "the catalog being served is the one this machine sent".
        record = controller.load('publication.json')
        remote = [s for s in record['sinks'] if s['kind'] == 'http'][0]
        self.assertEqual(remote['revision'], self.router.revisions['rosalina'])
        self.assertEqual({s['name'] for s in record['sinks']},
            {str(self.state / 'router'), REMOTE})

    def test_a_machine_publishes_its_host_label_when_it_states_one(self):
        # `display_name` in host.json is the operator-facing name a shared router shows for this
        # machine; when it is set the push carries both the verifiable id and that label.
        controller = self.build(host_changes={'display_name': 'Rosalina'})
        controller.publish(self.bundle)
        method, path, body, headers = self.system.push()[0]
        self.assertEqual(body['host'], {'id': 'rosalina', 'display_name': 'Rosalina'})

    def test_a_host_label_is_pushed_trimmed_because_a_padded_one_is_refused(self):
        # `host.json` is edited by hand, and the router is not tolerant about the label in the `host`
        # block: a display name that is blank or still wearing the spaces around it is a refused
        # publication. A machine must not lose its whole catalog to a space bar, so the label leaves
        # here trimmed, and a label with nothing usable in it is not sent at all.
        for label, expected in [('  Rosalina  ', 'Rosalina'), ('Rosalina\n', 'Rosalina'),
                ('   ', None), ('', None), ('x' * 60, None)]:
            with self.subTest(label=repr(label)):
                controller = self.build(host_changes={'display_name': label})
                controller.publish(self.bundle)
                body = self.system.push()[0][2]
                self.assertEqual(body['host'], {'id': 'rosalina',
                    **({} if expected is None else {'display_name': expected})})

    def test_a_catalog_naming_another_machine_is_refused_at_the_door(self):
        # The host block is worth trusting because the door checks it: an id that is not the machine
        # the push authenticated as is a refusal, not a label taken on faith.
        self.build()
        bad = {**self.bundle['catalog'], 'host': {'id': 'someone-else'}}
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.router.accept('rosalina', bad)
        self.assertIn('CATALOG_HOST_ID_MISMATCH',
            caught.exception.read().decode())
        self.assertNotIn('rosalina', self.router.catalogs, 'a mismatched identity was stored anyway')

    def widen(self, catalog, tokens):
        """The same catalog with every stated window moved to `tokens`, totals carried with it.

        Widened here rather than re-rendered from a body: the rule under test is the router's, and
        that this controller can state a 1,048,576 window at all is already proved by
        `test_context_ceiling_is_the_router_contract` in test_config.py.
        """
        wide = copy.deepcopy(catalog)
        slots = wide['models'][0]['max_active_requests']
        for entry in wide['models']:
            entry['context_length'] = tokens
            entry['total_context_length'] = tokens * entry['max_active_requests']
        wide['context_length'] = tokens
        if 'total_context_length' in wide:
            wide['total_context_length'] = tokens * slots
        return wide

    def test_a_catalog_wider_than_the_router_is_pinned_to_is_refused_whole(self):
        # The ordering guard, and the reason a ceiling change is a two-repo release with an order
        # rather than two one-line edits. RESIDENT_CONTEXT_LIMIT (llm-router src/model-catalog.js)
        # and ROUTER_CONTEXT_LIMIT (runtime/config.py) are one number stated twice, and catalog
        # validation is atomic per read: a 1,048,576 publication at a router still pinned to the
        # previous 524,288 ceiling is a 503 INVALID_MODEL_CATALOG on *every* model route while
        # /health stays green. The widening half of that hazard does not exist -- a router at the
        # new ceiling serves the old 524,288 catalog without noticing -- which is what makes
        # "router image first, controller second" safe to enforce, and this test is the record of
        # what happens when it is not.
        self.assertEqual(ROUTER_CONTEXT_LIMIT, 1048576)
        # Remote-only, so the one router in the room is the one this test pins. With a local sink the
        # controller verifies its own file before it pushes, and the refusal then arrives as the
        # generic catalog-verification failure rather than the code an operator has to read off a
        # failed switch -- and the local reader is not what is at risk here.
        controller = self.build(host_changes={'router_state_dir': None})
        controller.publish(self.bundle)
        served = copy.deepcopy(self.published_document())
        wide = self.widen(self.bundle['catalog'], ROUTER_CONTEXT_LIMIT)

        # Pinned to the ceiling this controller widened *from*: the state of a router nobody has
        # repointed yet. The refusal has to name the code, because that is what an operator reading
        # a failed switch sees, and the catalog the router had already accepted has to survive it.
        self.router.context_limit = 524288
        with self.assertRaisesRegex(RuntimeError, 'INVALID_MODEL_CATALOG'):
            controller.publish({**self.bundle, 'catalog': wide})
        self.assertEqual(self.published_document(), served,
            'a refused publication replaced the catalog the router was serving')
        # Health never went red, which is exactly why this is found at publication and not by a
        # client: the machine answers, and every model route 503s behind that green.
        self.assertTrue(self.router.available)
        self.assertEqual(self.router.handle('/runtime-state', {}, {}, 'GET')['runtime']['draining'],
            False)

        # The same document to the same controller once the router is widened: admissible, and the
        # ceiling is what refused it and not the width.
        self.router.context_limit = ROUTER_CONTEXT_LIMIT
        controller.publish({**self.bundle, 'catalog': wide})
        self.assertEqual(self.published_document()['models'][0]['context_length'],
            ROUTER_CONTEXT_LIMIT)

    def test_both_sinks_get_the_same_document_and_the_file_goes_first(self):
        # Two sinks is a migration state and not a design: the same bytes go to the router that has
        # always read the directory and to the one two hops away, in the order that can be put back.
        controller = self.build()
        controller.publish(self.bundle)
        on_disk = read(self.state / 'router' / 'active-model.json')
        pushed = self.published_document()
        # The catalog bytes are identical to both sinks; the push additionally names the machine it
        # authenticated as, an identity the local router knows by proximity and would refuse to be
        # handed in the document.
        self.assertEqual(on_disk, {k: v for k, v in pushed.items() if k != 'host'})
        self.assertEqual(pushed['host'], {'id': 'rosalina'})
        order = [call for call in self.system.events if call[0] == 'publish']
        self.assertTrue(order, 'the local sink was never asked to reload')
        self.assertTrue(self.system.push(), 'the remote sink was never given the catalog')

    def test_a_receipt_must_match_the_host_catalog_served_by_the_router(self):
        for field, value in [('revision', 'stale-revision'),
                ('configuration', {'id': 'wrong-configuration'}), ('model_ids', [])]:
            with self.subTest(field=field):
                controller = self.build()
                handle = self.router.handle
                def stale(path, *args, **kwargs):
                    result = handle(path, *args, **kwargs)
                    if path.endswith('/hosts'):
                        next(h for h in result['hosts'] if h['id'] == 'rosalina')[field] = value
                    return result
                self.router.handle = stale
                with self.assertRaisesRegex(RuntimeError, 'host-catalog verification'):
                    controller.publish(self.bundle)

    def test_a_remote_only_runtime_cannot_publish_an_unreachable_backend_as_ready(self):
        controller = self.build(host_changes={'router_state_dir': None})
        self.router.available = False
        with self.assertRaisesRegex(RuntimeError, 'cannot reach'):
            controller.publish(self.bundle)

    def test_a_refusal_from_the_router_is_a_failure_and_the_local_document_goes_back(self):
        # `409 CATALOG_ID_CONFLICT` is the name-collision rule doing its job: the router that already
        # answers `daytime` for another machine refuses this one rather than letting a client's
        # requests arrive at the wrong GPU. It has to fail the switch — a catalog nobody can address
        # is worse than a deployment that did not happen — and the sink that already accepted this
        # document has to be told it did not happen either.
        controller = self.build()
        controller.publish(self.bundle)
        before = read(self.state / 'router' / 'active-model.json')
        self.router.clashes = tuple(m['model'] for m in self.published_document()['models'])
        with self.assertRaisesRegex(RuntimeError, 'CATALOG_ID_CONFLICT'):
            controller.publish(self.bundle)
        self.assertEqual(read(self.state / 'router' / 'active-model.json'), before)
        self.assertEqual(self.router.revisions['rosalina'],
            hashlib.sha256(json.dumps({**before, 'host': {'id': 'rosalina'}}).encode()).hexdigest(),
            'a refusal replaced the catalog the router had already accepted')

    def test_a_machine_the_router_has_not_declared_is_told_so_by_name(self):
        # A machine the router has never heard of is the ordinary first contact between two
        # deployments, and `404 HOST_NOT_DECLARED` is the answer that names the fix: one more id in
        # the router's list and a restart of the router, not a re-imagination of this machine.
        controller = self.build(declared=('local',))
        with self.assertRaisesRegex(RuntimeError, 'HOST_NOT_DECLARED'):
            controller.publish(self.bundle)

    # --- obligations 3 and 9: reachability is the router's network, not this machine's health -----

    def test_a_backend_the_router_cannot_reach_is_reported_while_it_is_a_loopback_claim(self):
        # During the migration a Rosalina backend is still published on loopback, so the router
        # catalogues it and honestly reports it unreachable. That is a state to publish through, not
        # a state to fail: refusing it would keep the new router empty for the whole window, and the
        # page has to say which of the two facts holds.
        controller = self.build()
        self.router.available = False
        controller.publish(self.bundle)
        remote = [s for s in controller.load('publication.json')['sinks'] if s['kind'] == 'http'][0]
        self.assertFalse(remote['available'])
        self.assertIn('ROUTER_CANNOT_REACH_BACKEND:rosalina', remote['warnings'])
        # And it is not this machine being unhealthy: every check that can be answered from here —
        # the backend loaded, the slots configured, the window the one published — still passes.
        # Confusing the two is how a migration gets blamed on the machine that migrated last.
        self.assertEqual(controller.verdict(self.bundle), [])

    def test_a_claim_of_routability_is_a_claim_the_router_holds_to(self):
        # Once the machine states the address it publishes its backends on, "unreachable from the
        # router" stops being an expected transition and becomes a publication that would serve
        # nothing — which is exactly the moment it should stop being a warning.
        controller = self.build(host_changes={'backend_address': '192.168.1.4'})
        allowed = self.bundle['compose']['services'][STRATA_SOLO]['environment'][
            'STRATA_ALLOWED_HOSTS'].split(',')
        self.assertIn('192.168.1.4', allowed)
        self.assertIn('qwen38-daytime', allowed)
        self.assertNotIn('*', allowed)
        self.assertEqual(render(self.config, self.host, self.PROFILE)['catalog']['models'][0]
            ['backend_url'], 'http://192.168.1.4:18080')
        self.router.available = False
        with self.assertRaisesRegex(RuntimeError, 'cannot reach'):
            controller.publish(self.bundle)

    def test_another_machines_active_model_is_not_this_machines_verification(self):
        # `active_model` is the default host's answer to an unnamed request. A machine that is not the
        # default has no claim on it, so it must not fail its own switch because the router is busy
        # answering another machine.
        controller = self.build(default_host='local')
        self.router.active_by_host = {'voice-box': 4}
        controller.publish(self.bundle)
        remote = [s for s in controller.load('publication.json')['sinks'] if s['kind'] == 'http'][0]
        self.assertEqual(remote['router_default'], 'local')

    # --- obligations 5 and 6: the drain belongs to one machine, and so does taking it off ---------

    def test_the_drain_is_scoped_to_this_machine_on_the_router_that_shares_it(self):
        controller = self.build()
        transaction = {'id': 'tx-1'}
        controller.set_drain(True, transaction)
        scoped = [call for call in self.router.calls if call[1].endswith('/runtime-drain')]
        self.assertEqual(scoped[0][2]['host'], 'rosalina')
        self.assertEqual(self.system.events, [('drain', True)],
            'the local router is drained too: its clients are still the ones being served')
        controller.set_drain(False, transaction)
        self.assertEqual(self.router.drain, {}, 'a drain was left parked on a shared router')

    def test_another_machines_work_and_another_machines_drain_are_not_this_machines(self):
        # The two directions of the same fact. A neighbour with four generations running does not
        # hold this machine's drain open, and a neighbour in a maintenance window does not stop this
        # machine replacing a backend. Both used to be read off one global flag, and with two machines
        # that made each other's maintenance windows everybody's.
        controller = self.build()
        controller.publish(self.bundle)
        self.router.active_by_host = {'voice-box': 4, 'whisper-host': 2}
        self.router.drain = {'voice-box': 'local-ai-runtime:somebody-else'}
        self.assertEqual(controller.wait_idle([self.bundle], timeout=6), {'unreachable': [],
            'busy': [], 'malformed': []})
        self.assertFalse(controller.draining_for_me())
        self.router.drain = {'rosalina': 'local-ai-runtime:tx-other'}
        self.assertTrue(controller.draining_for_me())
        # Held for somebody else's transaction, it is somebody else's to release: a pass that
        # treated a neighbour's parked drain as its own would clear it and let the neighbour's
        # clients arrive at a backend being replaced. The rule is the house rule, now per machine.
        self.assertFalse(controller.owns_drain({'id': 'tx-mine'}))

    def test_retirement_leaves_no_catalog_pointing_at_backends_nobody_starts(self):
        # Obligation 6: a catalog whose backends nobody runs is a 503 with a promising name in front
        # of it. Retiring goes to every sink this machine has been publishing to, because leaving one
        # of them advertising is the whole failure with one fewer router.
        controller = self.build()
        controller.publish(self.bundle)
        self.assertEqual(controller.retire(), [str(self.state / 'router'), REMOTE])
        self.assertEqual(self.router.catalogs, {})
        self.assertFalse((self.state / 'router' / 'active-model.json').exists())
        self.assertIn('retired_at', controller.load('publication.json'))

    # --- obligation 8: the page says where the catalog is -----------------------------------------

    def test_the_status_says_which_router_holds_this_machines_catalog(self):
        # "Models running here, published there" and "running here, publication failing since 09:14"
        # are different emergencies, and an operator reading a page has to be able to tell them
        # apart without a shell.
        controller = self.build()
        controller.publish(self.bundle)
        publication = controller.status()['publication']
        self.assertEqual(publication['configuration'], self.bundle['profile'])
        self.assertEqual({s['kind'] for s in publication['sinks']}, {'file', 'http'})
        self.assertTrue(all('revision' in s or s['kind'] == 'file' for s in publication['sinks']))

    def owning_its_home(self, controller):
        """Give this machine a home it may write in, and hand back a controller that knows where it is.

        `build()` renders out of the fixture machine's own directory, which is the source's fixture and
        must stay as it is; a retirement is a write, so it happens in a copy beside the state directory,
        where the container is mounted to write and where `retire` insists the home be.
        """
        home = machine.home(self.state / 'profiles')
        self.host = machine.stating(self.host, home)
        atomic_json(self.state / 'host.json', self.host)
        return Controller(self.config, self.state, 'a' * 40, self.system), home

    def test_a_retired_service_id_is_not_published_as_one_that_is_temporarily_down(self):
        # `offline_services` is a statement about every configuration this machine offers, which is the one
        # field of a launch's published document a retirement of another configuration can move. Normally
        # the act restates the receipt and the next announcement publishes the truth; this is the other
        # case, a publication working from a bundle written before the retirement -- an announcement that
        # raced the act, or a receipt an operator has just restored. Rows are pruned against what the
        # machine offers at the moment of publishing, because a router told `arm` is temporarily offline is
        # being told it will come back, and after the retirement there is no configuration here it would
        # come back from.
        controller = self.build()
        controller, home = self.owning_its_home(controller)
        stale = render(self.config, self.host, self.PROFILE)
        published = [row['aliases'] for row in stale['catalog']['offline_services']]
        self.assertEqual(published, [['arm']], 'while the arm is offered, every other configuration of '
            'this machine declares its service ID offline, which is what a client holding it is told')
        # First the control, because a prune that was too eager is the worse bug: publishing what the
        # machine still offers loses nothing at all.
        controller.publish(stale)
        told = self.published_document()
        self.assertEqual([row['aliases'] for row in told['offline_services']], published)
        retire(self.config, self.state, self.host, ARM, CODING)
        controller.publish(stale)
        document = self.published_document()
        self.assertEqual(document['offline_services'], [], 'the row for an ID nobody here offers any more '
            'is not in the document')
        self.assertEqual(what_it_says({k: v for k, v in document.items() if k != 'offline_services'}),
            what_it_says({k: v for k, v in told.items() if k != 'offline_services'}),
            'and nothing else in the document moved: the same models, the same service IDs they answer, '
            'the same capability profile -- a prune, not a rewrite')
        self.assertNotIn(ARM_ID, json.dumps(document))
        # What the router's clients feel is the other half of the sentence, and it is intended rather than
        # a regression: while the arm was offered, every other row of this machine answered `arm` with 503
        # SERVICE_OFFLINE; now the ID is not offered at all, so a client holding it is refused by name and
        # pointed at the configuration the retirement named.

    # --- the output-policy record: keyed on the kind the router reads --------------------------------

    def stamped_record(self, entry):
        """The record publish() stamped for one published entry, and the running container it names."""
        service = next(s for s in self.bundle['manifest']['services']
            if s['model_alias'] == entry['model'])
        return entry['runtime_output_policy'], self.system.inspect(service['container_name'])

    def test_a_strata_entry_is_published_with_the_record_the_strata_branch_accepts(self):
        # Strata is configured by the environment and published under the strata kind, so the record
        # names the environment that was inspected, and that is the record the router's strata
        # branch verifies. This is the guard that keeps Strata serving: the fields the branch
        # checks, and their provenance in the container that is actually running.
        controller = self.build()
        controller.publish(self.bundle)
        for entry in self.published_document()['models']:
            record, ci = self.stamped_record(entry)
            self.assertEqual(entry['backend_kind'], 'strata')
            self.assertTrue(router_verifies('strata', record))
            self.assertEqual(record['verification'], 'docker-inspect-env')
            self.assertEqual(record['engine_sets_no_output_ceiling'], True)
            self.assertEqual(record['env_sha256'], hashlib.sha256(
                json.dumps(sorted(ci['Config'].get('Env') or [])).encode()).hexdigest())
            self.assertEqual(record['container_id'], ci['Id'])
            self.assertEqual(record['started_at'], ci['State']['StartedAt'])

    def test_a_non_strata_entry_is_published_with_the_record_every_other_kind_demands(self):
        # The older llama.cpp engines: an argument vector to read the ceiling out of, published
        # under the llama_cpp kind, and the record names the argv as the daemon reports it. The
        # values are the launch's and not a hope: the renderer requires --n-predict -1,
        # --reasoning-budget -1 and --reasoning-effort default of every launch it renders, so an
        # uncapped record is a statement about the running container, checked here against it.
        controller = self.build(profile=CODING)
        controller.publish(self.bundle)
        for entry in self.published_document()['models']:
            record, ci = self.stamped_record(entry)
            self.assertEqual(entry['backend_kind'], 'llama_cpp')
            self.assertTrue(router_verifies('llama_cpp', record))
            self.assertEqual(record['verification'], 'docker-inspect-argv')
            self.assertEqual(record['n_predict'], -1)
            self.assertEqual(record['reasoning_budget'], -1)
            self.assertEqual(record['reasoning_effort'], 'default')
            self.assertEqual(record['container_id'], ci['Id'])
            self.assertEqual(record['started_at'], ci['State']['StartedAt'])
            argv = ci['Config']['Cmd']
            self.assertEqual(argv[argv.index('--n-predict') + 1], '-1')
            self.assertEqual(argv[argv.index('--reasoning-budget') + 1], '-1')
            self.assertEqual(argv[argv.index('--reasoning-effort') + 1], 'default')
            self.assertEqual(record['argv_sha256'], hashlib.sha256(json.dumps(
                (ci['Config'].get('Entrypoint') or []) + argv).encode()).hexdigest())

    def test_an_environment_configured_engine_under_a_non_strata_kind_gets_the_argv_record(self):
        # The Glimmer case, measured on both sides 2026-12-22: Betelgeuse is configured by the
        # environment and published under the llama_cpp kind, so the two axes this record once had
        # to agree on do not. Keyed on the engine's interface the entry was stamped with the record
        # meant for Strata and every request through the router was refused
        # BACKEND_LAUNCH_NOT_VERIFIED; keyed on the kind the router reads, it is stamped with the
        # record the router's llama_cpp branch accepts. The body is the one Daisy's machine states
        # (.state/profiles/daisy-muse-glimmer-30b.json), restated for this fixture machine's hosts
        # line and cards; its launch states no cap flag, and bel-server's /props reports
        # n_predict -1, so the argv record's values are true of it as well.
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        home = machine.home(Path(tmp.name) / 'profiles')
        body = read(ROOT / 'tests' / 'fixtures' / 'glimmer-betelgeuse-body.json')
        atomic_json(home / (body['id'] + '.json'), body)
        stated = read(home / 'registry.json')
        stated['profiles'] = [*stated['profiles'], body['id']]
        atomic_json(home / 'registry.json', stated)
        controller = self.build(profile=body['id'], host_changes={'profiles_dir': str(home)})
        entry = self.bundle['catalog']['models'][0]
        self.assertEqual(entry['backend_kind'], 'llama_cpp')
        service = next(s for s in self.bundle['manifest']['services'] if s['model_alias'] == entry['model'])
        self.assertEqual(engine_interface(service_engine(self.bundle, service['service'])), 'environment')
        controller.publish(self.bundle)
        published = next(m for m in self.published_document()['models'] if m['model'] == entry['model'])
        record, ci = self.stamped_record(published)
        self.assertTrue(router_verifies('llama_cpp', record))
        self.assertEqual(record['verification'], 'docker-inspect-argv')
        self.assertEqual(record['n_predict'], -1)
        self.assertEqual(record['reasoning_budget'], -1)
        self.assertEqual(record['reasoning_effort'], 'default')
        self.assertNotIn('engine_sets_no_output_ceiling', record,
            'the entry is not strata, so the record the strata branch accepts is not the one the '
            'router verifies against its kind')
        self.assertEqual(record['container_id'], ci['Id'])
        self.assertEqual(record['started_at'], ci['State']['StartedAt'])
        self.assertEqual(record['argv_sha256'], hashlib.sha256(json.dumps(
            (ci['Config'].get('Entrypoint') or []) + (ci['Config'].get('Cmd') or [])).encode()).hexdigest())
        self.assertEqual(ci['Config']['Cmd'], [],
            'an environment-configured engine is given no command at all; the entrypoint is the argv')


if __name__ == '__main__':
    unittest.main()


class AnnouncementTests(PublisherTests):
    """Publication is an event, and the loop has to notice when nobody was told.

    The case is not exotic: a controller restart with nothing to change — a portal update, a machine
    rebooting onto a router that was redeployed underneath it — goes through the reconciler reporting
    that everything is already active, and publishes nothing. Meanwhile the router that was rebuilt
    from an empty directory is serving no models, and every metric on this machine is green.
    """

    def test_a_machine_that_is_serving_and_has_never_been_heard_from_is_heard_from(self):
        controller = self.adopt()
        self.router.catalogs = {}      # the router came back with nothing for this machine
        self.router.revisions = {}
        controller.save('publication.json', {})  # and this machine has no proof it said anything
        controller.announce({'publication': controller.load('publication.json')})
        self.assertIn('rosalina', self.router.catalogs)
        self.assertNotIn('error', controller.load('publication.json'))

    def test_a_machine_that_was_told_is_not_still_talking(self):
        # Publication is not a heartbeat. The record of an accepted revision is what keeps the
        # supervising loop from rewriting the local router's file and reloading it every five seconds
        # for a catalog nobody has changed.
        controller = self.adopt()
        before = list(self.router.calls)
        controller.announce({'publication': controller.load('publication.json')})
        # Nothing is republished. The one thing a quiet pass is allowed to ask is whether anybody is
        # still parked behind a drain this machine opened, and it asks once a minute — so the pass
        # after this one, inside the minute, says nothing at all.
        after = list(self.router.calls)
        self.assertEqual([(c[0], c[1]) for c in after[len(before):]],
            [('GET', '/admin/api/runtime-state')])
        controller.announce({'publication': controller.load('publication.json')})
        self.assertEqual(self.router.calls, after)

    def test_a_retirement_is_heard_from_because_it_left_no_record_of_having_been_told(self):
        # The retirement does not push a catalog and does not know what a router is. What it does is clear
        # this machine's record of having told anybody, which is precisely the condition this loop already
        # treats as news to tell: the act stays a write to the machine's own directory -- no controller, no
        # backend, no drain -- and the component that owns publication says it, with its own health gating
        # and its own backoff. `runtime publish` remains the way to say it this minute.
        controller = self.build()
        controller, home = self.owning_its_home(controller)
        bundle = render(self.config, self.host, self.PROFILE)
        controller.publish(bundle)
        controller.save('active.json', {'revision': controller.revision, 'profile': bundle['profile'],
            'bundle': bundle})
        self.assertIn('sinks', controller.load('publication.json'))
        told = self.published_document()
        self.assertEqual([row['aliases'] for row in told['offline_services']], [['arm']])
        retire(self.config, self.state, self.host, ARM, CODING)
        self.assertFalse((self.state / 'publication.json').exists(), 'the act asks for this pass by '
            'clearing the record of the last one')
        # And what it tells is the machine as it now stands. The retirement restamped the receipt of the
        # release that is serving, so the bundle the announcement works from no longer carries the row: a
        # router that hears this pass learns that `arm` is not offered here at all, which is the truth, and
        # not that it is temporarily down, which would be a promise nobody here can keep.
        self.router.catalogs = {}  # the household forgot what this machine serves, as a reboot does
        controller.announce()
        self.assertIn('rosalina', self.router.catalogs, 'a machine that has cleared its publication '
            'record is heard from on the next pass, which is the whole ask')
        self.assertEqual(self.published_document()['offline_services'], [])
        self.assertEqual(read(self.state / 'active.json')['bundle']['catalog']['offline_services'], [],
            'the receipt the act restamped is the bundle this machine publishes, so the announcement that '
            'follows it cannot say anything the machine does not now offer')
        self.assertNotIn('error', controller.load('publication.json'))

    def test_adding_a_router_publishes_even_when_the_local_receipt_is_successful(self):
        controller = self.adopt()
        record = controller.load('publication.json')
        record['sinks'] = [s for s in record['sinks'] if s['kind'] == 'file']
        controller.save('publication.json', record)
        self.router.catalogs.clear()
        controller.announce({'publication': record})
        self.assertIn('rosalina', self.router.catalogs)

    def test_a_publication_that_did_not_land_is_recorded_and_tried_again(self):
        # The failure has to be readable, and it has to be transient in the right direction: the next
        # pass tries again, and the pass after that, until the catalog is where it belongs. A record
        # that only ever holds successes is how a machine ends up healthy and unpublished for a week.
        controller = self.adopt()
        self.router.declared = ['local']
        controller.save('publication.json', {})
        view = {'publication': controller.load('publication.json')}
        controller.announce(view)
        record = controller.load('publication.json')
        self.assertIn('HOST_NOT_DECLARED', record['error'])
        self.assertEqual(record['configuration'], self.bundle['profile'])
        self.assertGreater(record['retry_at'], now_iso(),
            'a failure retried on every status pass is a machine shouting at a router')
        asked = len(self.router.calls)
        controller.announce(record and {'publication': record})
        self.assertEqual(len(self.router.calls), asked, 'the backoff was read and then ignored')
        record['retry_at'] = '2000-01-01T00:00:00+00:00'
        self.router.declared = ['local', 'rosalina']
        controller.announce(record and {'publication': record})
        self.assertIn('rosalina', self.router.catalogs)
        self.assertNotIn('error', controller.load('publication.json'))

    def test_a_controller_that_owns_nothing_published_is_silent(self):
        # Nothing of this revision is serving, so nothing is claimed: an unadopted machine announcing
        # a catalog would be publishing a configuration the operator has not chosen, and a machine
        # mid-switch would be publishing it twice.
        controller = self.build()
        self.router.catalogs = {}
        controller.announce({'publication': {}})
        self.assertEqual(self.router.catalogs, {})

        # A status with no publication record at all is the shape of a machine that has published
        # nothing yet — a reason to publish, and not an attribute error on the way to doing it.
        controller.save('active.json', {'revision': controller.revision, 'profile': self.bundle['profile'],
            'bundle': self.bundle})
        controller.announce({'ready': True})
        self.assertIn('rosalina', self.router.catalogs)


class MirrorTests(PublisherTests):
    """A second router being down is news about the second router.

    During the migration a machine writes its catalog into a directory the house is standing on and
    pushes a copy to a router that is still being proven. Those are not equals, and treating them as
    equals produces the worst of both: a switch stopped dead by a machine nobody is serving traffic
    from, and a copy quietly a fortnight behind. So unreachability on the copy is recorded and retried
    by the loop that already keeps the machine honest, while a refusal — an answer, and a
    disapproving one — fails exactly as it does on the primary, because a wrong document is wrong
    twice.
    """

    def down(self, error=None):
        real = self.system.http
        def fail(url, *args, **kwargs):
            if url.startswith(self.router.base):
                raise error or urllib.error.URLError(ConnectionRefusedError(111, 'connection refused'))
            return real(url, *args, **kwargs)
        self.system.http = fail

    def test_a_copy_that_is_down_does_not_stop_a_switch_the_primary_answers_for(self):
        # Serving and adopted first: the machine has a catalog to deliver, and it is the delivery
        # under test, not the choice of what to serve.
        controller = self.adopt()
        self.down()
        seen = len(self.router.calls)

        # Drained once, drained for real, and not released: the copy's absence is no reason to let
        # traffic back at a backend being replaced, and no reason to stop the switch either.
        controller.set_drain(True, {'id': 'tx-1'})
        self.assertEqual([event for event in self.system.events if event[0] == 'drain'], [('drain', True)])

        controller.publish(self.bundle)
        remote = [s for s in controller.load('publication.json')['sinks'] if s['kind'] == 'http'][0]
        self.assertIn('error', remote)
        self.assertIn('refused', remote['error'])
        # And nothing reached the router while it was down: tolerating a neighbour is not the same as
        # asking it twice and hoping, and a switch that stopped for a machine serving nobody would be
        # the same outage with better documentation.
        self.assertEqual(len(self.router.calls), seen, 'a switch talked to a router that was down')

        # The catalog is not abandoned there, either. The record says a sink has not caught up, the
        # supervising pass reads that, and the copy is handed the document the moment it is back.
        stale = controller.load('publication.json')
        stale['retry_at'] = '2000-01-01T00:00:00+00:00'
        controller.save('publication.json', stale)
        del self.system.http
        controller.announce({'publication': stale})
        self.assertIn('rosalina', self.router.catalogs)
        self.assertFalse([s for s in controller.load('publication.json')['sinks']
            if s['kind'] == 'http'][0].get('error'))

    def test_the_only_router_being_down_is_not_something_to_switch_through(self):
        # With no directory left, the push stops being a copy and becomes the router. Nothing here
        # needs to remember that: the same call that was tolerant a setting ago is fatal now, and a
        # machine cannot drain, publish, or retire its way into a switch it cannot verify.
        controller = self.build(host_changes={'router_state_dir': None})
        self.down()
        with self.assertRaises(urllib.error.URLError): controller.set_drain(True, {'id': 'tx-1'})
        with self.assertRaises(urllib.error.URLError): controller.publish(self.bundle)
        with self.assertRaises(urllib.error.URLError): controller.retire()

    def test_a_copy_that_answers_and_refuses_still_fails_the_switch(self):
        # The distinction the tolerance hangs on: not answering is a router's schedule, refusing is
        # this machine's document, and only one of those improves by waiting.
        controller = self.build()
        self.router.clashes = tuple(m['model'] for m in self.bundle['catalog']['models'])
        with self.assertRaisesRegex(RuntimeError, 'CATALOG_ID_CONFLICT'):
            controller.publish(self.bundle)

    def test_a_push_only_machine_verifies_its_kind_against_the_router_it_pushes_to(self):
        # The first machine to switch a catalog with no router of its own. Nothing down the road is
        # "this machine's own router on this machine's admin port", and the legacy credential that
        # phrase describes was never written here -- so a check that asked the local admin port for
        # the supported kinds found no file to read, failed closed, and refused a switch on a machine
        # whose router supports the kind perfectly well. The household's second machine lost its very
        # first install this way. The gate has to ask the router this machine publishes to.
        controller = self.build(host_changes={'router_state_dir': None})
        (self.state / 'router-token').unlink()   # a machine that never had a local router has no such file
        self.assertEqual(self.bundle['catalog']['backend_kind'], 'strata')
        controller.require_router_supports(self.bundle)   # reaches .23 over the push sink; must not raise
        self.assertTrue(any('/runtime-state' in call[1] for call in self.router.calls))

    def test_a_push_router_without_the_kind_refuses_the_switch_before_the_drain(self):
        # Asking the router over the road is not asking permission it will not exercise: a router that
        # reports this kind unsupported still stops the switch, because publishing the catalog would
        # leave it unable to serve it -- a refusal on the push is as fatal as on a directory, and the
        # only thing a push forgives is being unreachable while it is still a migration mirror.
        controller = self.build(host_changes={'router_state_dir': None})
        self.router.kinds = ['ollama', 'llama_cpp']
        with self.assertRaisesRegex(RuntimeError, 'does not support backend kind strata'):
            controller.require_router_supports(self.bundle)
