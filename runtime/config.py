"""Render launch configuration and discovery from the same profile definitions.

Three words carry the whole model, and none of them is a time of day:

* a **configuration** is one selectable decision: the models this machine loads and the cards they
  load on. It names them in its own `models` list, and how many there are is a fact about that file;
* a **model** is one thing loaded on one set of cards, identified by the id a client routes on
  (`qwen3.8-27b-q8_0-tensor-next`), which is also its Compose service key. One model on two cards, one
  model across all four, and two models with the cards divided between them are three configurations,
  not three kinds of anything;
* a **service ID** is the name a client sends. It belongs to the LLM Router contract, not to this
  vocabulary: `daytime` and `nighttime` are service IDs, and a configuration may point any of them at
  whichever models it actually runs. `nighttime` answering from the same backend as `daytime` is a
  placement fact, not a contradiction.

GPU group keys in `.state/host.json` (`gpu_ids`, `gpu_names`, `cuda_order`), the shared vision GPU
(`vision_gpu_id`, `vision_gpu_name`, `vision_cuda_device`) and the container names are operational
identifiers, deliberately still the historical ones; see docs/deployment.md and docs/shared-vision.md.

A second machine is a setting, not a fork. `.state/host.json` names it (`host_id`) and states what its
cards can execute (`gpu_architectures`); every profile states which hosts it was built for (`hosts`),
and a configuration of another machine is refused rather than offered. What the house calls a
configuration is therefore only half the story of what runs: the other half is which machine is
asking, which is why `configurations_for()` -- and never a list this file keeps -- is what anything that
offers a choice reads. See docs/deployment.md, "More than one machine".

A configuration is a decision one machine makes about its own cards, so a machine keeps it. Each host
states the directory its configuration bodies live in (`profiles_dir`) and, beside them, which
configurations it offers, in what order, what it renamed and what it retired (`registry.json` in the
same directory). What is in this file is what is *not* machine-specific: the vocabulary above, the
schema a body has to satisfy, the validators that refuse a body that breaks one of them, the engines a
body may boot, the contract a launch publishes, and the rules a rename and a retirement follow. Taking
a configuration out of service on one machine is an act on that machine, and it is not a question about
this repository. See `profiles_home()` and `machine_registry()`, and docs/deployment.md, "A machine's
own configurations".
"""
import copy
import hashlib
import json
import os
import re
from pathlib import Path

# There is no list of configurations here, and there is no table of renames and retirements. Which
# configurations exist was always a fact about the machines that keep them -- each one is a measurement
# of one box's cards, memory and patience -- and a repository that holds the list is a repository an
# operator has to ask before taking one out of service. A machine states its own answer in
# `registry.json` beside the bodies: which it offers, in the order it offers them, what it renamed, what
# it retired and what replaced it, and what it starts on when nothing is recorded. `machine_registry()`
# reads that record and refuses rather than falling back on an opinion written in this file, and
# `configurations_for(host)` is the only thing anything that offers a choice consults.
#
# What stays here is what no one machine owns: the vocabulary at the top of this file, the schema a body
# has to satisfy, the validators that refuse a body that breaks one of them, the engines a body may
# boot, the contract a launch publishes, and the rules a rename and a retirement follow. The history
# those tables used to carry -- which levers were measured and retired on which box, and what a retired
# name was replaced by -- is on the machine that made those measurements, in its own record, and in
# docs/deployment.md beside the numbers it was measured with. The bodies this suite exercises the
# vocabulary against are fixtures now: `tests/fixtures/profiles`, the bodies of the house's two machines
# as they are kept on those boxes, with a record beside them.
#
# Every configuration publishes a service alias a contract client can address: a client that only ever
# sends `daytime` -- which is what LLM Router's CLIENT_CONTRACT.md tells it to do -- always has something
# to send on the machine it is aimed at. Publishing no service alias at all is not an option: that is a
# catalog a contract client cannot address, which is the same hole as nothing serving. Which alias a
# machine publishes is its own fact -- Rosalina's configurations answer `daytime`, Daisy's answer
# `daisy` -- and ServiceIdentityTests asserts it for every configuration every record offers.
# Machine-owned configurations (2026-10-28). A configuration is a decision one machine makes about its
# own cards, its own memory and its own measurements, so a configuration lives where it is kept:
# `profiles_dir` in `.state/host.json` names the directory this machine keeps its configuration bodies
# in, and `<profiles_dir>/registry.json` is that machine's answer to "which configurations does this
# machine offer" -- their order, what it renamed, what it retired, and what it starts on when nothing is
# recorded. Taking one out of service is then an act on that machine, and `runtime retire-profile` is the
# lever that performs it: the body goes out of the machine's own directory and the name out of its own
# record, with nothing in this repository to ask. `runtime registry` reads the record back and says what
# the machine is offering, what it has taken out, and what it keeps beside it. What stays here is what is
# not machine-specific: the schema a body must satisfy, the validators that refuse a bad one, the engines
# a body may boot, the service-identity contract a launch publishes, and the rules a retirement follows.
#
# `PROFILES_VERSION` is the version of that vocabulary, and `runtime/update.py` reads it out of a target
# revision's source for the same reason it once read CONFIGURATIONS: the revision doing the checking is
# the one already deployed, and it has to know whether the revision it is being asked about keeps its
# configurations on the machine or in this file. A target that states it is answered from this machine's
# own record; a target that states CONFIGURATIONS instead is an older revision, and is answered from its
# source. The name is kept for exactly that reason: the updaters sitting on both boxes right now look for
# `PROFILES_VERSION`, so the revision that deletes the last of this file's own lists has to keep saying
# it under this spelling or it cannot be deployed by them.
PROFILES_VERSION = 1
REGISTRY_FILE = 'registry.json'
# The fields a machine's own record may state, so a registry that names a field this revision does not
# understand refuses instead of quietly ignoring the fact it was trying to state.
REGISTRY_FIELDS = ('schema_version', 'profiles', 'renamed', 'retired', 'default_profile')
PAIR_GROUPS = ('daytime', 'nighttime')
# A model running alone can select from every text group in the host inventory.
EXCLUSIVE_GROUP = 'all'
# A model that names its cards itself, in `text_gpu_uuids`, instead of taking a pair: the
# spelling `recipe.compile_recipe` has always given a non-solo recipe, and one an
# environment-configured engine profile may state too. It is not a group and reserves no
# group; the selection is the placement, and it is refused without one.
ASSIGNED_GROUP = 'assigned'
GPU_UUID = r'GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}'
# LLM Router's resident-catalog ceiling (RESIDENT_CONTEXT_LIMIT in the router's model-catalog.js).
# The ladder: llm-router 7235329 and later carried 262144, the native window of the Qwen3.8 models;
# 0d9dc83 doubled it to 524,288 on 2026-10-18; this revision carries 1,048,576, the native window of
# the Qwen4-35B-A3B pack. Both steps went out as coordinated releases -- router image first, then
# this controller, in that order and never the reverse -- because catalog validation is atomic per
# read: a publication above a router's ceiling 503s every model route until that router is
# repointed, while the widening half of the hazard does not exist, a wide router serving the old
# catalog without noticing. A window above a model's *trained* one is rope scaling and the profile
# must state the ring it ships on (engine_rope_scaling); Qwen4's trained window is this ceiling
# itself and needs no scaling of its own, so a 1,048,576 profile states `--rope-scaling none` and
# the yarn checks never fire. The measurements are in docs/deployment.md. Older routers reject
# catalogs above 524288, and older still above 262144 and 163840.
ROUTER_CONTEXT_LIMIT = 1048576


def require_router_context(tokens):
    require(type(tokens) is int and 0 < tokens <= ROUTER_CONTEXT_LIMIT,
        f'Context must be within the current router contract: 1–{ROUTER_CONTEXT_LIMIT} tokens')


def read(path):
    return json.loads(Path(path).read_text())


def profiles_home(config_dir, host=None):
    """The directory a machine keeps the bodies of its own configurations in.

    `profiles_dir` in `.state/host.json` says where, and it is stated as the same path inside the
    container as outside it: the directory rides along with the state directory, which is already where
    this machine's cards, its release receipts, its operator's names and its selected live release are,
    and which Git never sees. That is the whole point of moving a configuration here -- it becomes a fact
    about the box that runs it, alongside every other fact about the box that runs it.

    A host that states nothing looks in `config/profiles` beside its config directory, which is where a
    body has always been found if nothing else was said. That is a poor place for a machine to keep a
    decision -- it sits inside the checkout Git updates, and a fresh clone would arrive with none -- so the
    documented arrangement is `profiles_dir` in `.state/host.json`, beside the release receipts and the
    card identities, where a configuration is a fact about the box that runs it. Wherever the home is, the
    record beside the bodies is what says which configurations this machine offers.
    """
    value = (host or {}).get('profiles_dir')
    if value is None:
        return Path(config_dir) / 'profiles'
    require(isinstance(value, str) and value and Path(value).is_absolute() and '..' not in Path(value).parts,
        'profiles_dir, if a host states it at all, is the absolute directory this machine keeps its '
        'configurations in -- the same path inside the container as outside it, because it is mounted the '
        'way the model root is')
    return Path(value)


def machine_registry(config_dir, host=None):
    """What a machine states about its own configurations: which it offers, in the order it offers them,
    what it renamed, what it retired, and what it starts on when no release has been recorded.

    `<profiles_dir>/registry.json` is that record, and it is read before anything this revision states.
    A configuration exists on the machine that keeps it; this repository holds the rules a machine uses
    to write one and the vocabulary a retirement is recorded in, not a list of who has what.

    The order is in the record because it is not nothing. It is the order an operator reads the picker in,
    and the order this machine's configurations are walked in when a page or a listing describes them -- so
    it is stated, and never an accident of how files sort. It is not the order that costs a drain: a rendered
    bundle describes the one configuration it was asked to render, and the sequence the digest sees inside it
    is that body's own `models` list. Two machines offering the same configurations in different orders are
    the same two machines offering them.

    A home with no record is a machine that has not said what it offers, and it refuses. There is nothing
    here for it to fall back on, and there was never a list here that was this revision's to hold.
    """
    home = profiles_home(config_dir, host)
    record = home / REGISTRY_FILE
    if not record.is_file():
        require(False, REGISTRY_FILE + ' is not there at ' + str(home) + ', and this revision keeps no list '
            'of configurations for a machine to fall back on. Which configurations exist is a fact about '
            'the machine that keeps them: state profiles_dir in .state/host.json as the directory this '
            'machine keeps its configuration bodies in, and write ' + REGISTRY_FILE + ' beside them saying '
            'which ones it offers')
    stated = read(record)
    unknown = sorted(set(stated) - set(REGISTRY_FIELDS))
    require(not unknown, REGISTRY_FILE + ' states ' + ', '.join(unknown) + ', which is nothing this '
        'revision understands about a machine\'s own configurations')
    require(stated.get('schema_version') == PROFILES_VERSION, REGISTRY_FILE + ' states schema_version '
        + json.dumps(stated.get('schema_version')) + '; this revision reads version '
        + str(PROFILES_VERSION) + " of a machine's registry")
    names = stated.get('profiles')
    require(isinstance(names, list) and names and all(isinstance(name, str) and name.strip() for name in names),
        REGISTRY_FILE + ' must state "profiles" as a non-empty list of the configuration ids this machine '
        'offers, in the order it offers them')
    duplicates = sorted({name for name in names if names.count(name) > 1})
    require(not duplicates, REGISTRY_FILE + ' offers ' + ', '.join(duplicates) + ' more than once')
    selectable = tuple(names)
    offered = set(selectable)
    missing = sorted(name for name in selectable if not (home / (name + '.json')).is_file())
    require(not missing, 'This machine offers ' + ', '.join(missing) + ', and ' +
        ', '.join(str(home / (name + '.json')) for name in missing) + ' is not there. A configuration is a '
        'body this machine keeps in its own directory; a name in a record with no body beside it is a '
        'decision nothing can launch')
    bodies = {}
    for name in selectable:
        try:
            bodies[name] = read(home / (name + '.json'))
        except json.JSONDecodeError as error:
            require(False, str(home / (name + '.json')) + ': ' + REGISTRY_FILE + ' offers ' + name +
                ', and the body beside it is not JSON this revision can read: ' + error.msg)
    # What else the directory holds. A body a machine keeps is either a configuration its record offers
    # or a model one of those configurations loads; anything else is a leftover, and a leftover in the
    # directory a machine reads its decisions out of is a definition that looks selectable to the next
    # person who reads it and is not. That is the failure the record exists to prevent, so it is checked
    # here, where the record is read, and not only when somebody remembers to ask.
    loads = {model for body in bodies.values() for model in (body.get('models') or [])
        if isinstance(model, str)}
    stray = sorted(path.stem for path in home.glob('*.json') if path.name != REGISTRY_FILE
        and path.stem not in offered and path.stem not in loads)
    require(not stray, 'This machine keeps ' + ', '.join(str(home / (stem + '.json')) for stem in stray) +
        ' in its own directory, and nothing there says what it is for: ' + REGISTRY_FILE + ' does not offer '
        + ', '.join(stray) + ', and no configuration it offers loads ' + ', '.join(stray) + '. A body a '
        'machine keeps is either a configuration it offers or a model one of them loads')
    renamed, retired = dict(stated.get('renamed') or {}), dict(stated.get('retired') or {})
    for field, rows in (('renamed', renamed), ('retired', retired)):
        require(all(isinstance(old, str) and isinstance(new, str) and old.strip() and new.strip()
            for old, new in rows.items()), REGISTRY_FILE + ' must state ' + field + ' as a mapping from an '
            'old configuration id to the id it resolves to')
    unoffered = sorted(new for new in (*renamed.values(), *retired.values()) if new not in offered)
    require(not unoffered, REGISTRY_FILE + ' resolves a name to ' + ', '.join(unoffered) + ', which this '
        'machine does not offer: a rename or a retirement has to point at a configuration that is actually '
        'here, or the refusal it exists to give names something nobody can select')
    both = sorted((set(renamed) | set(retired)) & offered)
    require(not both, REGISTRY_FILE + ' records ' + ', '.join(both) + ' as renamed or retired while also '
        'offering it, which is a configuration that is and is not')
    default = stated.get('default_profile')
    if default is not None:
        require(isinstance(default, str) and default.strip(), REGISTRY_FILE + "'s default_profile is not a "
            'configuration id')
        require(default in offered, REGISTRY_FILE + ' starts this machine on ' + default + ', which it does '
            'not offer')
    return {'selectable': selectable, 'renamed': renamed, 'retired': retired,
        'default': default}


def profile_body(config_dir, host, name):
    """One configuration body, read out of the home of the machine that keeps it."""
    path = profiles_home(config_dir, host) / (name + '.json')
    require(path.is_file(), name + ': no configuration body at ' + str(path) + ', and this machine keeps '
        'the configurations it offers in its own directory')
    definition = read(path)
    if 'schema_version' in definition:
        from .recipe import compile_recipe
        definition = compile_recipe(definition, read(path.parent / 'library' / 'index.json'),
                                    host, read(Path(config_dir) / 'shared.json'))
    require(definition.get('id') == name, name + ': profile file id differs from its filename')
    return definition


# A deployment is one machine, and which machine it is used to be an assumption. Three names carry
# it now: `host_id` in `.state/host.json` names the machine, `gpu_architectures` names what its
# cards can actually execute, and `hosts` on a profile names the machines that profile was built
# for. This is the same rule the house applies to every other fact -- what is not stated is a fact
# that drifts -- aimed at the specific failure of rendering a measured launch onto hardware it was
# never measured on, which spends a drain to arrive at a model that cannot start.
HOST_ID = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?')
# One budget for every name a person reads in a hurry -- a machine's label, an operator's rename --
# because they are read in the same picker, and the part of a name that distinguishes two rows is the
# end of it, which is what a long machine label pushes off the line.
NAME_MAX = 48


def host_id(host):
    """The machine these host settings belong to, or None when they do not say.

    Absent is deliberately not an error. The private settings of a host that is already serving are
    edited by an operator and not by a release, so a deployment whose `host.json` names no host
    keeps the registry it has always seen instead of waking up with nothing selectable. Naming
    itself is what turns the filter on, on both sides.
    """
    value = (host or {}).get('host_id')
    if value is None:
        return None
    require(isinstance(value, str) and HOST_ID.fullmatch(value),
        "host_id, if a host states it at all, is a lowercase slug of letters, digits and '-', not a "
        "hostname, a path or a GPU UUID")
    return value


def host_display_name(host):
    """The operator's own word for this machine, or None when they have not chosen one.

    It is the label a shared router shows for the machine and the prefix every model of the machine is
    published with, so it is the one place both read it. It is handed on **trimmed**: a `host` block
    whose display name is blank or padded is a refused publication, and a refusal there costs the
    machine its whole catalog, not just the label an operator fat-fingered into a private setting. A
    label of no usable shape -- blank, not one printable line, longer than any other name here -- is
    not used at all, which leaves the machine called by the slug it also states.
    """
    value = (host or {}).get('display_name')
    if not isinstance(value, str) or not value.strip() or not value.strip().isprintable():
        return None
    value = value.strip()
    return value if len(value) <= NAME_MAX else None


def host_name(host):
    """What this machine is called when something of it needs a name said out loud.

    The operator's label when they gave one and the `host_id` slug otherwise, because both are facts
    the machine states about itself and a slug is still the truth a client can act on. None only when
    the machine names itself neither way: the house rule for an unstated fact is that it is not
    invented, and a model published by a machine that has not said which one it is gets the name it
    always had.

    Read tolerantly, like the rest of what a person edits in `host.json` -- a label that is not a
    printable line falls back to the slug rather than becoming a page that will not load.
    """
    return host_display_name(host) or host_id(host)


ENV_NAME = re.compile(r'[A-Z][A-Z0-9_]*')
URL = re.compile(r'https?://[^\s/]+(?:/\S*)?$')


def router_target(host):
    """Where this machine sends its catalog when the router is not on its own filesystem, or None.

    The router's contract asks a publisher for exactly three facts: the router's address, the machine
    the publisher is speaking for, and the name of the variable holding its credential. Two of the
    three are already in these settings — `host_id` says which machine this is, and a machine that
    published a catalog under somebody else's name would be offering its own backends under another
    machine's addresses — so the definition holds the other two and the host ID is not stated twice.
    Stating the same fact in two files is how one of them ends up wrong.

    The credential is named and never stored: the value arrives in the container environment the way
    every other secret here does, and a repository that held a bearer token would be a repository
    that leaks it. Absent the whole definition means the historical handoff — write the marker into
    `router_state_dir` and tell the router to reload — which is what a machine whose router is the
    machine it runs on still does, and what Rosalina keeps doing beside a push during the migration.

    There are two credentials, because the router has two listeners' worth of trust. `token_env` is the
    publisher: by the router's own contract it is a write credential for one host's catalog, and it
    cannot change drain state — deliberately, so a runtime that is compromised cannot drive the router.
    But a switch behind a remote router *has* to drain it, so the machine needs the control credential
    as well, and `admin_token_env` names it. A deployment with one secret sets the two to the same
    variable and says so in one line; a deployment that cares says which machine can publish and which
    can close the door.
    """
    value = (host or {}).get('router_target')
    if value is None:
        return None
    require(isinstance(value, dict),
        "router_target is an object stating 'url' and 'token_env'; anything else is a typo in a "
        "private setting, not a publication target")
    unknown = sorted(set(value) - {'url', 'token_env', 'admin_token_env'})
    require(not unknown, 'router_target states ' + ', '.join(unknown) +
        '; the router is given a URL, two credential names, and this machine\'s host_id, and nothing else')
    url = value.get('url')
    require(isinstance(url, str) and URL.fullmatch(url),
        "router_target.url is the router's admin base, e.g. http://192.168.1.23:11435")
    token_env = value.get('token_env')
    require(isinstance(token_env, str) and ENV_NAME.fullmatch(token_env),
        "router_target.token_env names the environment variable holding the publisher token, e.g. "
        "CATALOG_PUSH_TOKEN — the name, never the value")
    require(host_id(host),
        'router_target publishes as this machine, so host.json has to state host_id: the router '
        'refuses a push from an id it has not declared, and a machine that guesses its own name '
        'gets a catalog nobody can address')
    admin_token_env = value.get('admin_token_env', 'ADMIN_TOKEN')
    require(isinstance(admin_token_env, str) and ENV_NAME.fullmatch(admin_token_env),
        "router_target.admin_token_env names the variable holding the router's control token, e.g. "
        "ADMIN_TOKEN — the name, and again not the value")
    return {'url': url.rstrip('/'), 'token_env': token_env, 'admin_token_env': admin_token_env,
        'host': host_id(host), 'token': os.environ.get(token_env, ''),
        'admin_token': os.environ.get(admin_token_env, '')}


def backend_bind_address(host):
    """The address a backend's port is published on: loopback until the router lives elsewhere.

    The port has always been published, because the router on this machine's own Docker network was
    never the only way in — but on `127.0.0.1`, which is the honest answer while the router is a
    neighbour container and a lie the moment it is another machine. Naming an address here moves the
    binding and the advertised URL together, which is the pair that has to agree.
    """
    value = (host or {}).get('backend_address')
    if value is None:
        return '127.0.0.1'
    require(isinstance(value, str) and value and not value.startswith('http'),
        "backend_address is a bare address this machine answers on, e.g. 192.168.1.4 — not a URL and "
        "not a hostname someone's Docker network happens to resolve")
    return value


def advertised_backend_url(host, definition):
    """The URL a *reader* of the catalog must use, which is not how this machine reaches itself.

    `http://qwen38-daytime:8080` is correct on the machine that resolves it and meaningless one hop
    away; the router's own documentation names that pair of facts as the classic multi-host mistake.
    A host that states no backend address is a host whose router is a neighbour, and the container
    name stays right.
    """
    if (host or {}).get('backend_address') is None:
        return definition['catalog']['backend_url']
    return 'http://' + backend_bind_address(host) + ':' + str(definition['host_port'])


def gpu_architectures(host):
    """The CUDA architectures this host's cards execute, or None when the host does not say.

    This is the reading that keeps an image built for one generation off another machine: the images
    in service carry sm_86/sm_89 SASS and a Turing card cannot run a line of it. A host that states
    its architectures gets that checked while a configuration renders, before the drain rather than
    at the first kernel launch.
    """
    value = (host or {}).get('gpu_architectures')
    if value is None:
        return None
    require(isinstance(value, list) and value and all(isinstance(v, str) and v.isdigit() for v in value),
        'gpu_architectures, if a host states it at all, is a non-empty list of CUDA architecture '
        'numbers as strings, in the form an engine entry states them')
    return tuple(value)


def require_engine_architecture(name, host, engine):
    """Refuse an image that has no SASS for these cards.

    An engine built for another architecture is not a slow start: the container loads, answers the
    health check its own entry point writes, and dies at its first kernel launch -- for an exclusive
    model is nothing serving, after the drain. Checked against what the engine entry states
    it was built for, which is the same declaration a person reads to decide what to build.
    """
    built = tuple(str(arch) for arch in engine.get('cuda_architectures', []))
    stated = gpu_architectures(host)
    if stated is None or not built:
        return
    require(set(built) & set(stated), name + ': engine ' + engine['tag'] + ' carries SASS for CUDA '
        + '/'.join(built) + ', and this host states cards of CUDA ' + '/'.join(stated) +
        '. The image would start and refuse to compute, so the configuration is refused here rather '
        'than after the drain: build the engine for this architecture, or select a configuration of '
        'this host')


def profile_hosts(definition):
    """The machines a definition says it was built for.

    No default of "every machine": the pair of cards, the memory sizing and the artifact set *are*
    the machine, and a configuration that names no host is a configuration nobody has said where it
    runs. Naming hosts is cheap -- it is one line beside the engine it pins.
    """
    hosts = definition.get('hosts')
    require(isinstance(hosts, list) and hosts and all(
        isinstance(value, str) and HOST_ID.fullmatch(value) for value in hosts),
        str(definition.get('id')) + ': hosts must state at least one host this definition is built '
        'for, as a list of host_id slugs')
    return tuple(hosts)


def belongs_to_host(definition, host):
    """Whether this machine's settings entitle it to select this definition."""
    machine = host_id(host)
    return machine is None or machine in profile_hosts(definition)


def configurations_for(config_dir, host=None):
    """The selectable configuration ids for this host, in the order this machine offers them.

    The list is the machine's, read from its own record (`machine_registry`), and this is the one place
    the host's share of it is derived -- and every surface that offers a choice reads it here. Which
    bodies belong to which machine is still a refusal and not a suggestion: `hosts` is read off the body,
    so a definition built for another machine's cards does not become selectable here because somebody
    copied the file.
    """
    machine = host_id(host)
    selectable = machine_registry(config_dir, host)['selectable']
    if machine is None:
        return selectable
    home = profiles_home(config_dir, host)
    return tuple(name for name in selectable if machine in profile_hosts(read(home / (name + '.json'))))


def default_profile(config_dir, host=None):
    """What a host with no recorded release starts on.

    A machine states its own `default_profile` in its own record, and it is only a default where its
    hardware exists: on a host that does not run the paired 27B, the first configuration of its own order
    is the default, so a host is never started on a configuration that would refuse its selection. A
    machine that states no default starts on the first configuration of its own order, which is one reason
    the order in the record is a decision and not a layout.
    """
    selectable = configurations_for(config_dir, host)
    require(selectable, 'No configuration of this machine offers this host. ' + ', '.join(
        machine_registry(config_dir, host)['selectable']) + ' are what it offers, and none of them is '
        'built for the cards it states')
    stated = machine_registry(config_dir, host)['default']
    return stated if stated in selectable else selectable[0]


def resolve_profile(profile, config_dir=None, host=None):
    """Map a renamed configuration id to the id the machine running it uses.

    Only a rename resolves -- a retired name is not a rename and must keep refusing, because a retired
    configuration's backends are no longer described anywhere and launching one from memory is exactly the
    drift this house refuses. Callers that report the failure to a person use unknown_profile() instead,
    which says what to select.

    The renames are the machine's: pass the config directory and the host settings to read the record
    this machine keeps, which is what a machine-side rename of a machine-side configuration needs. With no
    config directory there is no machine to ask, and a name is only what it says it is: this revision keeps
    no renames of its own to resolve one with.
    """
    aliases = machine_registry(config_dir, host)['renamed'] if config_dir is not None else {}
    return aliases.get(profile, profile)


def unknown_profile(profile, config_dir=None, host=None):
    """The refusal for a name this machine does not run, naming what it does."""
    if config_dir is None:
        # Nothing is being asked. A configuration id is known to the machine that keeps it, and there is
        # no list in this revision for a name to be looked up in.
        return 'Unknown configuration ' + repr(profile) + '; no machine is being asked, and this revision ' \
            'keeps no configurations of its own for a name to be found among'
    registry = machine_registry(config_dir, host)
    offered = configurations_for(config_dir, host)
    message = 'Unknown or retired configuration ' + repr(profile) + '; current configurations: ' \
        + ', '.join(offered or registry['selectable'])
    replacement = registry['retired'].get(profile)
    if replacement is not None:
        message += '. ' + str(profile) + ' was retired; select ' + replacement
    return message


def context_label(tokens):
    return f'{tokens // 1024}K'


def model_id(definition):
    """The id a client routes on, which is the only thing a name can sensibly be attached to.

    A configuration is not an identity: two configurations can load the same model at two windows, and
    a machine can load several models at once. What the router addresses, what a request names, and
    what an operator means when they say "that model" is this string, so it is the key for a name too.
    """
    return definition['arguments']['--alias']


def default_name(definition, host=None):
    """What a model is called when nobody has renamed it: the machine, the model, and its session length.

    This is the whole naming rule, and it is one rule on purpose. The pair of parentheses is what a
    person reads first when two configurations are the same model at two windows, which is a question
    they ask from the page, the router's model list, and a terminal at the same rate. The machine in
    front of it is what a household with more than one box needs next: two machines can launch the same
    weights, and a model list that cannot say which row answers from where is a list a person has to
    remember. A machine that has not said which one it is says nothing, which is the name it had
    before there was more than one machine.
    """
    name = f"{definition['display_name']} ({context_label(definition['context_tokens'])})"
    machine = host_name(host)
    return f"{machine}: {name}" if machine else name


def display_name(definition, aliases=None, host=None):
    """The published display identity; the launch catalog, the CLI listing and the status page share it.

    An operator alias wins over the default, and nothing else about the launch changes when one is
    set. It is a name and not an identity: the model id, the service IDs a client sends, the Compose
    project and the container names are untouched by it, so renaming never drains, restarts or
    re-renders anything. A rename replaces the name the whole way, machine included: it is the operator
    saying what to call this model, and not a prefix handed to the default.
    """
    return (aliases or {}).get(model_id(definition)) or default_name(definition, host)


# Operator names live with the rest of the machine's private state, not in a profile file: a profile
# says what a model launches, and a name is what this house chose to call it. It is the same line
# AGENTS.md draws for host.json, and it is why `aliases.json` is Git-excluded with the UUIDs. Version
# 2 keys the names by model id; the version that keyed them by configuration id is read as a file of
# names for models this machine does not serve, which is what it is.
ALIASES_FILE = 'aliases.json'
ALIASES_VERSION = 2
ALIAS_MAX = NAME_MAX


def nameable_models(config_dir, host=None):
    """{model id: [configurations of this host that load it]} -- what may be given a name.

    Models are nameable and configurations are not, because a configuration is a placement decision
    and a model is the thing a person, a client, and a router all refer to. A model two configurations
    share gets one name, said the same way whichever of them is loaded.
    """
    return {model: summary['configurations']
        for model, summary in registry_summaries(config_dir, host).items()}


def clean_alias(model, value, nameable=None):
    """One validated operator alias: a trimmed printable line, or None to say "use the default".

    A refusal rather than a silent truncation, because the thing being typed is the label an
    operator will later read in a hurry to decide what a machine is running.
    """
    if nameable is not None:
        require(model in nameable, 'Unknown model ' + repr(model) + '; nameable: '
            + ', '.join(sorted(nameable)))
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    require(isinstance(value, str), 'An alias must be text or null, not ' + type(value).__name__)
    alias = value.strip()
    require(len(alias) <= ALIAS_MAX, 'An alias is at most ' + str(ALIAS_MAX) + ' characters')
    require(alias.isprintable() and '\n' not in alias and '\t' not in alias,
        'An alias is one printable line, ' + repr(alias))
    return alias


def read_aliases(path, nameable=None):
    """This machine's aliases, tolerantly: the page and the health poll read it every few seconds.

    A missing file is the ordinary state and says nothing. A file that cannot be read or parsed, or
    that names a model this machine does not serve, is reported as a one-line note and the rest is
    used: a typo in an operator preference must not turn a serving machine into a page that does not
    load, and it must not be silently ignored either.
    """
    path = Path(path)
    if not path.exists():
        return {}, None
    try:
        stored = read(path)
    except Exception as error:
        return {}, 'Saved aliases could not be read and are not in use: ' + str(error)
    if not isinstance(stored, dict) or not isinstance(stored.get('aliases'), dict):
        return {}, 'Saved aliases are malformed and are not in use'
    keys = list(stored['aliases'])
    unknown = sorted(key for key in keys if nameable is not None and key not in nameable)
    aliases = {}
    for key, value in stored['aliases'].items():
        if (nameable is not None and key not in nameable) or not isinstance(value, str) or not value.strip():
            continue
        aliases[key] = value.strip()[:ALIAS_MAX]
    note = None
    if unknown:
        note = 'Ignored aliases for models this machine does not serve: ' + ', '.join(unknown)
    return aliases, note


def catalog_names(config_dir, host=None, aliases=None, profile=None):
    """{model id: display name} as this machine publishes its catalog right now.

    Read back at publish time rather than baked into a stored bundle, because a restoration and a
    re-announcement publish the bundle they were handed and a name is not part of what they restore:
    a machine that comes back from a failed switch would otherwise republish a name it stopped using
    and stay that way, since publication is an event and a stale-but-successful record is not retried.

    `profile` says *which* configuration is being published, and it is not a nicety. One model id can
    be launched by several configurations of one machine that describe it differently -- the same
    weights at two session lengths, or on two cards instead of four -- and a document about the launch
    that is running should call it what the launch that is running calls it. Without a profile there is
    no launch in hand to ask, so the registry answers and the first definition of each model stands.
    """
    config_dir = Path(config_dir)
    if profile is not None:
        try:
            definition = profile_body(config_dir, host, resolve_profile(profile, config_dir, host))
            launched = {model_id(model): display_name(model, aliases, host)
                for model in models_of(config_dir, definition, host)}
        except Exception:
            # A release can restore a bundle whose configuration has since left the registry, and a
            # machine coming back is not the moment to refuse a name because a name went missing.
            launched = {}
        if launched:
            return launched
    return {model: summary['display_name']
        for model, summary in registry_summaries(config_dir, host, aliases).items()}


def registry_summaries(config_dir, host=None, aliases=None):
    """Every model this host serves or could serve, with the names it is published by.

    One pass for the whole registry, because three surfaces -- the page, the CLI listing, and the
    catalog about to be published -- must not each walk the profile files and reach their own opinion.
    """
    config_dir = Path(config_dir)
    shared = read(config_dir / 'shared.json')
    models = {}
    for name in configurations_for(config_dir, host):
        definition = profile_body(config_dir, host, name)
        for model in models_of(config_dir, definition, host):
            entry = models.setdefault(model_id(model), {'configurations': [], 'definition': model})
            entry['configurations'].append(name)
    return {model_id(entry['definition']): {**model_summary(config_dir, entry['definition'], shared, host,
            aliases), 'configurations': sorted(entry['configurations'])}
        for entry in models.values()}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def without_offline_services(bundle):
    """A rendered bundle with the published catalog's list of offline service IDs taken back out of it.

    `offline_services` is the one field of a bundle that describes what this machine is *not* running, and it
    is read out of the machine's whole record -- every configuration it offers, not only the one being
    launched. So it is also the one field that taking a configuration out of service is meant to move: the
    ids a retired configuration published stop being ids this machine offers, which is the point of the act
    and not a drain. The deep copy is the whole care this takes -- a caller hands a receipt to this, and a
    receipt is not scratch paper.
    """
    reduced = copy.deepcopy(bundle)
    reduced.pop('config_sha256', None)
    (reduced.get('catalog') or {}).pop('offline_services', None)
    return reduced


def launch_sha256(bundle):
    """The digest of the part of a rendered bundle that predicts what runs.

    Everything `config_sha256` covers except `catalog.offline_services`: the Compose services with their
    images, mounts, ports and GPU reservations, the model entries, the manifest, the artifact list, and
    everything the catalog says about what *is* loaded. Two bundles with the same `launch_sha256` start the
    same containers with the same weights on the same cards; they may still publish different lists of what
    is offline, and a machine that has just taken a configuration out of service publishes a different list
    by definition. It is computed when asked rather than stored in the bundle, because `config_sha256` is the
    identity of a release and nothing here is spending a re-render of every machine's launch to say so.
    """
    return digest(without_offline_services(bundle))


def launch_differences(before, after):
    """Where two rendered bundles differ, once the offline service list is out of the way.

    Names and not digests, as far down as an operator reasons: `compose.services.<model>` for a container
    that moved, `catalog.context_length` for a published document that says something else about what is
    loaded, `artifacts` for a bundle whose declared weights changed. Two 64-character digests tell a person
    reading a refusal on their own machine that something changed -- which they know -- and not what.
    """
    before, after = without_offline_services(before), without_offline_services(after)
    moved = []
    for key in sorted(set(before) | set(after)):
        if before.get(key) == after.get(key):
            continue
        if not isinstance(before.get(key), dict) or not isinstance(after.get(key), dict):
            moved.append(key)
            continue
        for field in sorted(set(before[key]) | set(after[key])):
            if before[key].get(field) == after[key].get(field):
                continue
            if key == 'compose' and field == 'services':
                old, new = before[key].get('services') or {}, after[key].get('services') or {}
                moved += ['compose.services.' + service for service in sorted(set(old) | set(new))
                    if old.get(service) != new.get(service)]
                continue
            moved.append(key + '.' + field)
    return moved


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def service_engine(bundle, service):
    """Read both current per-service pins and previous single-engine release state."""
    manifest = bundle['manifest']
    entry = next(s for s in manifest['services'] if s['service'] == service)
    return entry.get('engine') or manifest['engine']


def is_exclusive(definition):
    """Whether the model must run alone in its configuration."""
    if '_plan' in definition:
        return definition['exclusive']
    exclusive = definition.get('exclusive', False)
    require(exclusive is True or exclusive is False, definition['id'] + ': exclusive must be true or false')
    if exclusive:
        require(definition['gpu_group'] == EXCLUSIVE_GROUP,
            definition['id'] + ': an exclusive model must name the "' + EXCLUSIVE_GROUP + '" GPU group')
    elif definition['gpu_group'] == ASSIGNED_GROUP:
        # `assigned` is a placement, not a group: it is only a name for a selection the
        # definition states itself, so a definition that asks for it and states none is
        # refused here rather than at the first lookup that cannot find the group.
        require(isinstance(definition.get('text_gpu_uuids'), list) and definition['text_gpu_uuids'],
            definition['id'] + ': an "' + ASSIGNED_GROUP + '" GPU group needs a text_gpu_uuids selection')
    else:
        require(definition['gpu_group'] in PAIR_GROUPS, definition['id'] + ': unknown GPU group')
    return exclusive


def parallel_slots(definition):
    """Backend slots: one by default; a solo configuration, which has every GPU, may run two."""
    slots = definition.get('parallel_slots', 1)
    require(type(slots) is int and slots in (1, 2), definition['id'] + ': parallel_slots must be 1 or 2')
    require(slots == 1 or is_exclusive(definition), definition['id'] + ': only a solo configuration may run two slots')
    return slots


def text_groups(host):
    """The text GPU groups this host declares, in the order a solo configuration reserves them.

    A machine with two text cards declares one pair and a machine with four declares two. `all` has
    always meant "every text GPU there is"; this is that fact read from the host instead of from a
    constant that assumed every machine looked like the first one.
    """
    groups = host['gpu_ids']
    require(isinstance(groups, dict) and groups and not set(groups) - set(PAIR_GROUPS),
        'host.json declares its text GPUs in groups named ' + ' and '.join(PAIR_GROUPS) +
        '; this host declares ' + (', '.join(sorted(groups)) if groups else 'nothing'))
    return [group for group in PAIR_GROUPS if group in groups]


def gpu_pair(host, group):
    """The text GPU UUIDs of one group this host actually declares.

    The refusal matters more than the lookup: a one-pair host handed a configuration of the second
    pair used to fail on a missing key or on a total that named four GPUs, and neither said that the
    machine simply does not have that many cards.

    A group holds one or two cards. Two is the pair shape every host has declared so far; one is
    what a three-text-card declaration leaves in its last group, which is the shape an experiment
    that cuts one card from a four-card machine takes (Daisy, 2026-12-11: the RTX 4080 cut from the
    Qwen4-35B-A3B text split to measure the three-card layer split against the four-card baseline).
    The count the host states is the count the renderer places, and nothing else changes with it:
    an exclusive configuration still reserves every declared text card, and the card ordinals are
    still the positions bus_order gives them.
    """
    groups = host['gpu_ids']
    require(group in groups, 'host.json declares no "' + str(group) + '" GPU group; this host declares '
        + ', '.join(text_groups(host)) + '. A configuration places its GPUs on groups this host states, '
        'and a host with fewer cards runs the configurations of a host with fewer cards')
    pair = groups[group]
    require(len(pair) in (1, 2) and all(x.startswith('GPU-') and 'REPLACE' not in x for x in pair),
        'Configure one or two real GPU UUIDs per group in host.json')
    return list(pair)


def text_gpus(host, definition):
    """Reserve the model's group, or the ordered subset specified in its profile."""
    if '_plan' in definition:
        return definition['_plan']['text']
    if definition.get('gpu_group') == ASSIGNED_GROUP:
        # The selection is the placement, and no group anchors it: there is no pair to
        # reserve first and then narrow. What the selection must name is a card this
        # host has -- its measured bus order where the host states one, which may
        # carry cards the pair groups do not declare, and the declared text GPUs
        # where it does not -- and never the shared vision card. `is_exclusive` has
        # already refused an assigned definition with no selection to read.
        selected = definition.get('text_gpu_uuids')
        require(isinstance(selected, list) and selected and all(isinstance(gpu, str) for gpu in selected),
            definition['id'] + ': text_gpu_uuids must be a nonempty list of text GPU UUIDs')
        require(len(selected) == len(set(selected)), definition['id'] + ': text_gpu_uuids repeats a card')
        bus = host.get('bus_order')
        pool = bus if isinstance(bus, list) and bus and all(isinstance(gpu, str) for gpu in bus) \
            else [gpu for pair in host['gpu_ids'].values() for gpu in pair]
        require(all(gpu in pool and gpu != host.get('vision_gpu_id') for gpu in selected),
            definition['id'] + ': text_gpu_uuids must name GPUs this host states and never the shared vision card')
        return list(selected)
    groups = text_groups(host) if is_exclusive(definition) else (definition['gpu_group'],)
    available = [gpu for group in groups for gpu in gpu_pair(host, group)]
    if 'text_gpu_uuids' not in definition:
        return available
    selected = definition['text_gpu_uuids']
    require(isinstance(selected, list) and selected and all(isinstance(gpu, str) for gpu in selected),
        definition['id'] + ': text_gpu_uuids must be a nonempty list of text GPU UUIDs')
    require(len(selected) == len(set(selected)), definition['id'] + ': text_gpu_uuids repeats a card')
    # A stated selection is a measurement of this machine, and a group is the anchor of the
    # exclusive rule rather than a fence around a placement: Daisy's trio (3090 + 4080 +
    # 4080 SUPER) spans the two groups the host declares, and no single group holds three
    # cards. The selection must still name text GPUs this host declares and never the shared
    # vision card; a model that states no selection keeps reserving its group, unchanged.
    declared = [gpu for group in text_groups(host) for gpu in gpu_pair(host, group)]
    require(all(gpu in declared and gpu != host.get('vision_gpu_id') for gpu in selected),
        definition['id'] + ': text_gpu_uuids must name text GPUs this host declares')
    return list(selected)


def gpu_names(host, definition):
    """Card names in the same order as text_gpus(); empty when the host does not name them."""
    if '_plan' in definition:
        return definition['_plan']['names']
    names = (host or {}).get('gpu_names') or {}
    if not names:
        return []
    if 'text_gpu_uuids' in definition:
        # Summaries also describe inactive profiles. An invalid choice is reported by its render gate.
        by_id = {gpu: label for group, ids in host['gpu_ids'].items()
            for gpu, label in zip(ids, names.get(group, []))}
        selected = definition['text_gpu_uuids']
        if not isinstance(selected, list):
            return []
        return [by_id[gpu] for gpu in selected if isinstance(gpu, str) and gpu in by_id]
    groups = text_groups(host) if is_exclusive(definition) else (definition['gpu_group'],)
    return [name for group in groups for name in names.get(group, [])]


# ------------------------------------------------------------------------------------ card power
# A card's power state is the one hardware fact this runtime writes as well as reads, and it is the
# one that comes from a campaign on a specific board rather than from a configuration. The split
# follows the house rule: the rungs, their numbers, the envelope they have to sit inside and the
# evidence behind them are source (config/undervolt.json), and which physical card runs which plan is
# operational state (`.state/host.json` -> `power_plans`). That mapping is an override and not a
# prerequisite: a ladder result belongs to a *model of board*, and the driver says which model is in
# the slot, so a card whose machine never spelled out the mapping still gets the rungs measured for
# its own model. `power_plans` then has three uses -- point a card at another plan, name a plan for a
# card the operator wants under different numbers, or say `null` for a card that must be offered
# nothing even though its model has been measured. A card no ladder has ever run -- `RTX 4080`,
# `RTX 3080` -- is offered no rung, because `330 W / 1905 MHz / +75` is a GA102 result and means
# nothing for an Ada board; it can still be reverted to stock or moved with numbers of your own.

POWER_FILE = 'undervolt.json'
POWER_RUNGS = ('safe', 'sensible', 'assertive')
# What a driver puts in front of the words a plan is keyed by. Nothing here is a match on its own:
# `NVIDIA GeForce RTX 4080 SUPER` and `RTX 4080 SUPER (AD103)` have to say the same card and nothing
# else, which is why `RTX 4080` never matches the SUPER's plan by being a shorter way of spelling it.
CARD_NAME_NOISE = ('nvidia', 'geforce', 'corp', 'corporation', 'company', 'limited', 'inc')


def card_model(name):
    """The model string of a card, from whatever words a driver or a human used for it.

    `NVIDIA GeForce RTX 4080 SUPER` -> `rtx4080super`, `RTX 4080 SUPER (AD103)` -> `rtx4080super`,
    `RTX 3080 Ti (GA102)` -> `rtx3080ti` and the plan id `rtx3080-ti` -> `rtx3080ti`. Everything that
    compares the result does it by equality: the codename in a plan's name is a comment about the
    silicon, and the vendor in a driver's name is a brand.
    """
    text = re.sub(r'\(.*?\)', '', str(name if name is not None else ''))
    return ''.join(word for word in re.split(r'[^a-z0-9]+', text.lower())
        if word and word not in CARD_NAME_NOISE)


def power_plan_for_name(registry, name):
    """The plan measured for this model of card, or None when the table has never seen one.

    This is what makes the feature work on a machine whose private settings never named a plan: the
    driver reports the model of what is in the slot, and a plan is a measurement of that model. It is
    never a guess across models -- no plan, no rungs -- and an explicit `power_plans` entry wins over
    it, because that is the operator overruling the measurement for one card.
    """
    model = card_model(name)
    if not model:
        return None
    for plan_id, plan in ((registry or {}).get('plans') or {}).items():
        if model in (card_model(plan_id), card_model((plan or {}).get('name'))):
            return plan_id
    return None


def read_power_registry(config_dir):
    """The rung table, validated. A malformed table is a refusal that names the key to fix.

    Validation is strict because these numbers are written to a live GPU: a rung whose offset is off
    the driver's step, or whose default names a rung that is not there, is a bug that only shows up
    as a card that will not boost during a serving day.
    """
    path = Path(config_dir) / POWER_FILE
    registry = read(path)
    require(isinstance(registry, dict) and isinstance(registry.get('plans'), dict),
        POWER_FILE + ': expected an object with a "plans" object inside it')
    envelope = registry.get('envelope') or {}
    require(all(isinstance(envelope.get(key), int) and envelope[key] > 0 for key in
            ('offset_step', 'offset_max', 'clock_min')),
        POWER_FILE + ': envelope needs integer offset_step, offset_max and clock_min, all positive')
    claimed = {}
    for plan_id, plan in registry['plans'].items():
        require(isinstance(plan_id, str) and re.fullmatch(r'[a-z0-9][a-z0-9-]*', plan_id),
            POWER_FILE + ': plan ids are lowercase slugs, not ' + repr(plan_id))
        require(isinstance(plan, dict) and isinstance(plan.get('name'), str) and plan['name'],
            POWER_FILE + ': plan ' + plan_id + ' needs a name')
        # A card that has no entry in `power_plans` is matched to a plan by the model string the
        # driver reported, so two plans claiming one model would make that card's rungs depend on the
        # order a table happens to iterate in.
        for model in {card_model(plan_id), card_model(plan.get('name'))} - {''}:
            require(model not in claimed or claimed[model] == plan_id,
                POWER_FILE + ': ' + repr(claimed.get(model)) + ' and ' + repr(plan_id) + ' are both '
                'the plan for a ' + model + ' card, and a card is matched to one plan')
            claimed[model] = plan_id
        rungs = plan.get('rungs')
        require(isinstance(rungs, dict) and rungs, 'plan ' + plan_id + ' needs at least one rung')
        offsets = []
        for name, rung in rungs.items():
            require(name in POWER_RUNGS, 'plan ' + plan_id + ': unknown rung name ' + repr(name) +
                '; a rung is one of ' + ', '.join(POWER_RUNGS) + ' so that "the middle one" means one thing')
            require(isinstance(rung, dict) and all(isinstance(rung.get(key), (int, float))
                    and not isinstance(rung[key], bool) and rung[key] > 0 for key in ('power', 'offset')),
                'plan ' + plan_id + ' rung ' + name + ': power and offset are positive numbers')
            # `clock_max: null` is a rung that asks for no clock lock at all, and on the machines that
            # need one it is a measured state rather than a missing number: a Turing floor written
            # below the top bin is not insurance, it is a decode penalty, so the honest rung leaves
            # the clocks where the driver put them. gpucard writes `-rgc` for it, and power.py leaves
            # `--clock-max` out of the argv.
            require(rung.get('clock_max', 'missing') is None or (
                isinstance(rung['clock_max'], (int, float)) and not isinstance(rung['clock_max'], bool)
                and rung['clock_max'] > 0),
                'plan ' + plan_id + ' rung ' + name + ': clock_max is a positive number, or null to '
                'leave the clocks unlocked')
            require(float(rung['offset']) % envelope['offset_step'] == 0,
                'plan ' + plan_id + ' rung ' + name + ': offset must sit on the driver\'s '
                + str(envelope['offset_step']) + ' MHz step')
            require(-envelope['offset_max'] <= rung['offset'] <= envelope['offset_max'],
                'plan ' + plan_id + ' rung ' + name + ': offset outside +/-' + str(envelope['offset_max']) +
                ' MHz proven on this driver')
            require(rung.get('clock_max') is None or rung['clock_max'] > envelope['clock_min'],
                'plan ' + plan_id + ' rung ' + name + ': a max clock at or below the floor locks the card up')
            offsets.append(rung['offset'])
        require(len(set(offsets)) == len(offsets), 'plan ' + plan_id + ': two rungs share an offset')
        # The ladder is a ladder: the more a rung undervolts, the fewer watts it may ask for. A table
        # that violates this is a rung that would raise the watt limit while lowering the voltage,
        # which is not what any of these campaigns measured.
        ladder = sorted(rungs.items(), key=lambda item: item[1]['offset'])
        watts = [rung['power'] for _, rung in ladder]
        require(all(watts[i] >= watts[i + 1] for i in range(len(watts) - 1)),
            'plan ' + plan_id + ': rungs must get no more watts as their offset grows')
        require(plan.get('default') in rungs, 'plan ' + plan_id + ': default must name one of its rungs ('
            + ', '.join(sorted(rungs)) + ')')
    return registry


def power_plans(host):
    """Which card runs which plan, from the deployment's private settings: {GPU-uuid: plan id}.

    Absent is a real answer, and it is the common one: it means the machine has never been told, and
    the card is matched to the plan measured for its own model instead. A plan id here overrides that
    -- it is how a card is pointed at another card's numbers, or at none: `null` turns the measured
    rungs off for one card even though its model has been through the ladder, which is what a board
    with a fault on it wants. A malformed entry is reported rather than dropped, because a typo'd
    UUID silently un-measures a card that was measured.
    """
    value = (host or {}).get('power_plans') or {}
    require(isinstance(value, dict), 'host.json power_plans is an object of GPU UUID -> plan id')
    for gpu, plan_id in value.items():
        require(re.fullmatch(GPU_UUID, gpu or ''),
            'host.json power_plans has a key that is not a full GPU UUID: ' + repr(gpu))
        require(plan_id is None or (isinstance(plan_id, str) and plan_id),
            'host.json power_plans entry for ' + gpu + ' must name a plan, or be null to offer this '
            'card no rung even though its model has a measured plan')
    return dict(value)


def power_plan(registry, plan_id):
    """One plan by id, or a refusal that lists the plans this revision actually has."""
    plans = (registry or {}).get('plans') or {}
    known = (', '.join(sorted(plans)) if plans else 'none yet')
    require(plan_id is not None, 'This card has no undervolt plan, so it has no rung to apply. A plan '
        'is a measurement of one model of card, and neither the driver nor this machine has said it '
        'is a model that has been through the ladder; this revision has plans for ' + known
        + '. It can still be reverted to stock or given values of your own')
    require(plan_id in plans, 'no undervolt plan named ' + repr(plan_id) + '; this revision knows '
        + known + '. A plan is a measurement, so a card that has not been through the ladder has no '
        'rung to apply')
    return plans[plan_id]


def power_rung(plan, name):
    """The three numbers of one rung, as the card agent takes them."""
    rungs = plan['rungs']
    require(name in rungs, 'plan ' + plan['name'] + ' has no rung ' + repr(name) + '; it has '
        + ', '.join(rung for rung, _ in sorted(rungs.items(), key=lambda item: item[1]['offset']))
        + ', in the order the ladder runs. Choose one of those, or set values of your own')
    rung = dict(rungs[name])
    rung['clock_min'] = None
    return rung


def power_request(body, envelope, limits=None):
    """Validate and normalise a write request against the envelope and the card's own watt bounds.

    `limits` is the card's reported (min, max) power limit from the last read: the driver is the only
    authority on what a particular board accepts, and it is read rather than assumed because a card
    swapped for another model of the same name changes the answer.
    """
    require(isinstance(body, dict), 'a JSON object naming the card and the action')
    allowed = {'gpu', 'action', 'rung', 'power', 'clock_max', 'offset', 'override'}
    require(not set(body) - allowed, 'power accepts only ' + ', '.join(sorted(allowed)) +
        '; this request also carries ' + ', '.join(sorted(set(body) - allowed)))
    gpu, action = body.get('gpu'), body.get('action')
    require(isinstance(gpu, str) and re.fullmatch(GPU_UUID, gpu),
        'gpu must be a full GPU UUID this machine reports')
    require(action in ('apply', 'revert', 'custom', 'read'),
        "action is 'apply' a named rung, 'revert' to stock, 'custom' with your own three numbers, or "
        "'read' this card again right now")
    require(isinstance(body.get('override', False), bool), 'override is true or false')
    step, ceiling = envelope['offset_step'], envelope['offset_max']
    request = {'gpu': gpu, 'action': action, 'override': bool(body.get('override')),
        'rung': None, 'power': None, 'clock_max': None, 'offset': None, 'clock_min': envelope['clock_min']}
    if action == 'read':
        require(not {'rung', 'power', 'clock_max', 'offset', 'override'} & set(body),
            'a read takes the card and nothing else')
    if action == 'apply':
        require(isinstance(body.get('rung'), str) and body['rung'],
            'apply names the rung to put the card at')
        request['rung'] = body['rung']
        require(not {'power', 'clock_max', 'offset'} & set(body),
            'apply takes a rung name, not numbers: use custom for numbers of your own')
    if action == 'apply' or action == 'custom':
        if action == 'custom':
            require(all(isinstance(body.get(key), (int, float))
                    for key in ('power', 'clock_max', 'offset')),
                'custom needs power in watts, clock_max in MHz and offset in MHz')
            request['power'] = body['power']
            request['clock_max'] = body['clock_max']
            request['offset'] = body['offset']
            require(request['clock_max'] > envelope['clock_min'],
                'a max clock at or below ' + str(envelope['clock_min']) +
                ' MHz leaves the card no P-state to idle in, which is what makes it crash at rest')
    raw = request['offset']
    if raw is not None:
        rounded = int(round(raw / step)) * step
        require(-ceiling <= rounded <= ceiling, 'offset must sit within +/-' + str(ceiling) +
            ' MHz: ' + str(ceiling) + ' is what this driver family has been held at without faulting, and'
            ' acceptance is not serving safety')
        request['offset'], request['offset_rounded'] = rounded, rounded != raw
    if request['power'] is not None and limits:
        low, high = limits
        require(low is None or request['power'] >= low,
            'this card reports a minimum of %.0f W' % low)
        require(high is None or request['power'] <= high,
            'this card reports a maximum of %.0f W' % high)
    return request


# ----------------------------------------------------------------------------------- machine power sets
# A *plan* is a measurement of one model of card and a *rung* is one state of it; neither answers the
# question "what were all the cards in this machine doing before I changed them", which is a question
# about a whole machine at a moment. A power set is that answer: the rung each physical card was
# sitting at, under a name an operator chose, so the set of cards goes back with one act.
#
# A set is a pointer, never a copy. Each line names a **rung** -- not its watts, not its clock cap --
# because a rung is a measurement that source owns and can revise, and a set that froze `330 W /
# 1905 MHz / +75` would keep applying yesterday's ladder after the campaign that measures it again.
# The numbers a save saw are kept beside the pointer as `witness`, so the page can say "this rung has
# moved since you saved it" instead of silently moving the card.
#
# What cannot be recorded faithfully is not recorded at all: a card at hand-written values has a clock
# lock nobody can read back on GeForce, so saving it refuses rather than saving a state that would come
# back different. `stock` is not stored; it is derived from what the machine reports right now, and it
# is the one set with no rungs in it.

SETS_NAME_MAX = 40
SETS_LIMIT = 24
STOCK_SET = 'stock'
POWER_SET_KINDS = ('rung', 'stock')


def power_set_name(name, taken=None, overwrite=False, purpose='save'):
    """One power set's name, validated, trimmed.

    The name *is* the id: it is what `--use-set` takes and what the page recalls by, so it is one
    printable line and nothing that would make two sets differ only in casing. `stock` belongs to the
    built-in and cannot be taken by a saved set, which is why a save refuses it and an apply accepts
    it. `purpose` says which side of that line this request is on: `save` may not step on `stock` and
    may not repeat a name without `overwrite`; `delete` may not delete what cannot be re-saved.
    """
    require(isinstance(name, str) and name.strip(),
        'a power set is named — the name is how it is recalled later, from the page or from '
        '`power --use-set NAME`')
    trimmed = name.strip()
    require(trimmed.isprintable() and '\n' not in trimmed and '\t' not in trimmed,
        'a power set name is one printable line, ' + repr(name))
    require(len(trimmed) <= SETS_NAME_MAX, 'a power set name is at most ' + str(SETS_NAME_MAX) +
        ' characters; it is read off a screen next to the cards it moves')
    require(purpose == 'apply' or trimmed.lower() != STOCK_SET,
        '`stock` is the set every machine has: every card it reports, back at the driver\'s own '
        'numbers. A saved set may not take that name, because then `apply stock` would mean two things')
    require(purpose != 'delete' or trimmed.lower() != STOCK_SET,
        'stock is not a saved set, so it is not a thing to delete: applying it puts the cards at '
        'stock, and a reboot does the same on its own')
    if purpose == 'save':
        taken = {str(key).strip().lower() for key in (taken or {})}
        require(overwrite or trimmed.lower() not in taken,
            'there is already a power set named ' + repr(trimmed) + '; saving again would replace the '
            'rungs it points at, so say overwrite if that is what you mean')
    return trimmed


def power_set_entry(gpu, entry):
    """One card's line of a power set: a pointer to a rung, or the word stock.

    Validated on the way in *and* on the way back out: this file is written by the runtime from a
    driver reading, and read by the runtime to move hardware, and a line that means neither of the two
    things it may mean must not be allowed to reach a card.
    """
    require(re.fullmatch(GPU_UUID, gpu or ''), 'a power set line is keyed by a full GPU UUID, not ' +
        repr(gpu))
    require(isinstance(entry, dict), 'the entry for ' + gpu + ' is an object naming what that card '
        'was sitting at')
    kind = entry.get('kind')
    require(kind in POWER_SET_KINDS, 'the entry for ' + gpu + ' is kind ' + repr(kind) +
        '; a line is `rung`, naming a measured rung of that card\'s plan, or `stock`, naming the '
        'driver\'s own numbers')
    saved = {'kind': kind}
    if kind == 'rung':
        require(isinstance(entry.get('rung'), str) and entry['rung'] in POWER_RUNGS,
            'the entry for ' + gpu + ' names rung ' + repr(entry.get('rung')) + '; a rung is one of ' +
            ', '.join(POWER_RUNGS))
        require(isinstance(entry.get('plan'), str) and entry['plan'],
            'the entry for ' + gpu + ' must say which plan its rung belongs to, because `sensible` is '
            'a number per model of card and a set that forgot which one is a guess')
        saved['rung'], saved['plan'] = entry['rung'], entry['plan']
        if entry.get('name'):
            require(isinstance(entry['name'], str) and entry['name'].isprintable(),
                'the entry for ' + gpu + ' carries a card name that is not printable text')
        saved['name'] = str(entry.get('name') or '')
        witness = entry.get('witness') or {}
        require(isinstance(witness, dict) and all(witness.get(key) is None or isinstance(witness[key],
                (int, float)) for key in ('power', 'offset')),
            'the witness for ' + gpu + ' is what the driver read at save time: watts and offset, or null')
        saved['witness'] = {key: witness.get(key) for key in ('power', 'offset')}
    return saved


def power_set_cards(cards):
    """A whole set's lines, validated: {GPU uuid: entry}."""
    require(isinstance(cards, dict) and cards, 'a power set names at least one card; a set of nothing '
        'is a name with nothing behind it')
    return {gpu: power_set_entry(gpu, entry) for gpu, entry in cards.items()}


def read_power_sets(path):
    """This machine's power sets, tolerantly: the page reads them every five seconds.

    The rule is the alias file's. A missing file is the ordinary state and says nothing. A file that
    cannot be read, or whose lines are not lines, is a one-line note and no sets -- an operator's
    machine that is serving is not stopped by a preference file with a comma missing, and it is not
    quietly stopped using it either. A line that is malformed inside an otherwise readable file is
    dropped and named, because the rest of the sets are still things you can apply.
    """
    path = Path(path)
    if not path.exists():
        return {}, None
    try:
        stored = read(path)
    except Exception as error:
        return {}, 'Saved power sets could not be read and are not in use: ' + str(error)
    if not isinstance(stored, dict) or not isinstance(stored.get('sets'), dict):
        return {}, 'Saved power sets are malformed and are not in use'
    sets, dropped = {}, []
    for name, entry in stored['sets'].items():
        cards = (entry or {}).get('cards') if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name.strip() or not isinstance(cards, dict) or not cards:
            dropped.append(str(name))
            continue
        lines = {}
        for gpu, line in cards.items():
            try:
                lines[gpu] = power_set_entry(gpu, line)
            except Exception:  # noqa: BLE001 - one bad line is that card's line, not the set's
                dropped.append(name + ' / ' + str(gpu))
        if not lines:
            dropped.append(name)
            continue
        sets[name.strip()[:SETS_NAME_MAX]] = {
            'saved_at': (entry or {}).get('saved_at'), 'cards': lines}
    note = ('Ignored malformed power set entries: ' + ', '.join(sorted(dropped))) if dropped else None
    return sets, note


def power_set_request(body, taken=None):
    """Validate a save / apply / delete of a power set.

    `omit` names cards a save should leave out of the photograph, and only a save takes it: an apply
    that silently skipped a card because of a flag meant for a save would be the loudest kind of
    surprise. Cards are named here by UUID or by enough of a name to be one card; resolving them to
    UUIDs is the runtime's job, because only the runtime knows what is in the slots.
    """
    require(isinstance(body, dict), 'a JSON object naming the action and the set')
    allowed = {'action', 'name', 'omit', 'override', 'overwrite'}
    require(not set(body) - allowed, 'a power set request accepts only ' + ', '.join(sorted(allowed)) +
        '; this request also carries ' + ', '.join(sorted(set(body) - allowed)))
    action = body.get('action')
    require(action in ('save', 'apply', 'delete'),
        "action is 'save' the cards as they are now under a name, 'apply' a named set to the cards, "
        "or 'delete' a saved set (`stock` is derived, not saved, and applying it is how you get stock)")
    require(isinstance(body.get('override', False), bool), 'override is true or false')
    require(isinstance(body.get('overwrite', False), bool), 'overwrite is true or false')
    name = power_set_name(body.get('name'), taken=taken, overwrite=bool(body.get('overwrite')),
        purpose=action)
    request = {'action': action, 'name': name, 'omit': [], 'override': bool(body.get('override')),
        'overwrite': bool(body.get('overwrite'))}
    if 'omit' in body:
        require(action == 'save', 'only a save leaves cards out; an apply writes the cards the set '
            'names and skips only cards that are no longer in the machine')
        omit = body['omit']
        require(isinstance(omit, list) and all(isinstance(item, str) and item.strip() for item in omit),
            'omit is a list of cards to leave out of the set, by UUID or by enough of a name to be one card')
        request['omit'] = [item.strip() for item in omit]
    return request


def service_key(definition):
    """The key this model's Compose service and manifest entry are filed under.

    It is the model id, because a launch is identified by what it loads: two models on one machine are
    two services, and a machine that later loads a different model has a different service rather than
    the same slot refilled. Container names, ports and GPU reservations come from the profile and are
    unaffected by any of this.
    """
    return model_id(definition)


def vision_devices(host, group, options, draft_on_vision=False, selected=None):
    """A shared encoder GPU is never a member of either text pair."""
    vision = host.get('vision_gpu_id')
    if vision is None and selected is None:
        return None
    if vision is not None:
        require(isinstance(vision, str) and re.fullmatch(GPU_UUID, vision),
            'vision_gpu_id must be a full GPU UUID')
    pairs = host['gpu_ids']
    require(vision not in [gpu for pair in pairs.values() for gpu in pair],
        'Shared vision GPU must be distinct from all text GPUs')
    if selected is None:
        order = host.get('cuda_order', {}).get(group)
        require(isinstance(order, list) and len(order) == 2 and len(set(order)) == 2
            and set(order) == set(pairs[group]),
            'cuda_order must explicitly order the two text GPU UUIDs for each group')
    else:
        order = selected
    indices = [str(i) for i in range(len(order))]
    text_cuda = ['CUDA' + i for i in indices]
    require(sorted(options.get('--device', '').split(',')) == sorted(text_cuda),
        'Language-model devices must list the selected text GPUs: ' + ','.join(text_cuda))
    require(len(options.get('--tensor-split', '').split(',')) == len(order),
        'Language-model tensor split must contain one value per text GPU')
    if '--main-gpu' in options:
        require(options['--main-gpu'] in indices, 'Main GPU must remain on a text GPU')
    if '--spec-draft-device' in options and (vision or not draft_on_vision):
        # A profile that declares draft_on_vision_gpu may put its draft beside the shared projectors;
        # the text model itself still never uses the vision GPU.
        draft_devices = [*text_cuda, 'CUDA' + str(len(order))] if draft_on_vision else text_cuda
        require(options['--spec-draft-device'] in draft_devices,
            'Draft model must remain on a text GPU')
    overrides = options.get('--override-tensor', [])
    if isinstance(overrides, str):
        overrides = [overrides]
    require(all(re.fullmatch(r'.+=(CPU|' + '|'.join(text_cuda) + ')', item) for item in overrides),
        'Tensor overrides must target CPU or a text GPU, never the vision GPU')
    require(options.get('--no-mmproj-offload') is True and options.get('--mmproj-device') == 'none',
        'Profiles must retain their CPU vision defaults; configure GPU vision in host.json')
    return [*order, vision] if vision else None


def exclusive_devices(host, options, text):
    """CUDA order for a solo configuration: the four text GPUs, then the vision GPU.

    Nothing else is loaded to share the vision GPU, so it carries the projector and
    may also carry the MTP draft. The language model itself stays on the four text GPUs.
    """
    vision = host.get('vision_gpu_id')
    require(vision is not None,
        'Exclusive profiles require a configured vision GPU (vision_gpu_id) for the projector and MTP draft')
    require(isinstance(vision, str) and re.fullmatch(GPU_UUID, vision), 'vision_gpu_id must be a full GPU UUID')
    require(vision not in text, 'Shared vision GPU must be distinct from all text GPUs')
    text_cuda = [f'CUDA{i}' for i in range(len(text))]
    vision_cuda = f'CUDA{len(text)}'
    listed = options.get('--device', '').split(',')
    require(len(listed) == len(text_cuda) and set(listed) == set(text_cuda),
        'Exclusive language-model devices must list each of ' + ','.join(text_cuda) + ' exactly once')
    if '--tensor-split' in options:
        require(len(options['--tensor-split'].split(',')) == len(text),
            'Exclusive tensor split must contain exactly one value per text GPU')
    if '--main-gpu' in options:
        require(options['--main-gpu'] in [str(i) for i in range(len(text))], 'Main GPU must remain on a text GPU')
    if '--spec-draft-device' in options:
        require(options['--spec-draft-device'] in [*text_cuda, vision_cuda], 'Draft model must use a reserved GPU')
    overrides = options.get('--override-tensor', [])
    if isinstance(overrides, str):
        overrides = [overrides]
    require(all(re.fullmatch(r'.+=(CPU|CUDA[0-%d])' % (len(text) - 1), item) for item in overrides),
        'Tensor overrides must target CPU or a text GPU, never the vision GPU')
    require(options.get('--no-mmproj-offload') is True and options.get('--mmproj-device') == 'none',
        'Profiles must retain their CPU vision defaults; configure GPU vision in host.json')
    return [*text, vision], vision_cuda


def reserved_cuda_order(host, text_devices, vision):
    """The reserved cards in the order the container numbers them, and so the ordinals they take.

    The engines that configure themselves from the environment start their inference and encoder
    children with `CUDA_DEVICE_ORDER=PCI_BUS_ID` (Strata's child_env and vision_env), so the
    container numbers the cards it is given in the host's PCI bus order and *not* in the order they
    are reserved. A host that states that order -- `bus_order`, every card it declares, PCI-ascending
    -- therefore places the shared vision card at the ordinal its bus holds among them, and the text
    cards at the ordinals they hold beside it. A host that states none keeps the derivation this
    renderer has always used: the shared card appended after the text cards and numbered
    len(text_devices). That is the ordinal its bus holds on a host whose shared card is the highest
    of the reserved set -- every host this has been true of until Daisy, where the shared card sits
    on the lowest bus and is therefore the *first* card the container numbers, not the last.

    The controller has no GPU access, so the order is the host's measured statement and not a guess:
    what is checked here is that the list names exactly the cards this host declares, in some order;
    which order they are in is the host's answer about its own bus.
    """
    cards = [*text_devices, vision]
    bus = host.get('bus_order')
    if bus is None:
        return cards
    declared = [gpu for pair in host['gpu_ids'].values() for gpu in pair]
    # The list must name every card this host declares -- both text pairs and the shared vision
    # GPU -- but it may name more: a bus_order is the host's measured statement of its own PCI
    # bus, and a machine may carry cards it does not declare as text (Daisy's idle RTX 2080 Tis
    # since the trio move). Those extras are ordering context, not reservations; what is checked
    # is that every declared card appears exactly once and the order within the list is obeyed.
    require(isinstance(bus, list) and all(isinstance(item, str) for item in bus)
        and len(set(bus)) == len(bus)
        and all(gpu in bus for gpu in [*declared, vision]),
        'bus_order must name every card this host declares -- both text pairs and the shared '
        'vision GPU -- as full GPU UUIDs, each once. The container numbers the cards it is given '
        'in the host\'s PCI bus order; cards physically present but not declared may also appear '
        'and are ordering context only, while the order within the list is the host\'s measured '
        'statement of its bus and is obeyed as stated')
    position = {gpu: index for index, gpu in enumerate(bus)}
    return sorted(cards, key=lambda gpu: position[gpu])


def engine_vision_gpu(name, host, engine, options, environment, text_devices):
    """The shared vision GPU as an engine that configures itself from the environment sees it.

    Two facts have to arrive, and neither of them is an argument this engine takes: the card has to
    be in the container at all, and the image encoder has to be told to run on it alone. The first
    is the reservation plus the visible list; the second is the variable this house's entrypoint
    overlay writes into the engine's own run config, because the engine reads the encoder's card
    from that file and its setup has no flag for it (docs/shared-vision.md).

    The direction is the one the llama.cpp profiles already take: the profile states the cheaper
    default and host.json opts into the shared card. So the profile keeps `--vision no`, and a host
    that names a vision_gpu_id turns it on. Returns the GPUs to reserve and the encoder's device
    index, or the text GPUs and None where the host has no vision GPU or the engine has no switch
    for one, which is a card nothing in that container would ever use.
    """
    vision = host.get('vision_gpu_id')
    if vision is None:
        return list(text_devices), None
    require(re.fullmatch(GPU_UUID, vision) and vision not in text_devices,
        'Shared vision GPU must be distinct from all text GPUs')
    device_variable = engine['environment'].get('--vision-device')
    if device_variable is None:
        # An engine that cannot be told which card its encoder runs on keeps that card out of its
        # container, which is what it was built for: a visible GPU nothing in the container can name
        # is a card taken off the table for no reason. The mapping is the engine's declaration.
        return list(text_devices), None
    require(engine['environment'].get('--vision') is not None, name +
        ': this engine maps --vision-device but not --vision, so it can place an encoder it is '
        'never told to start')
    requested = str(options.get('--vision', 'no')).lower()
    require(requested in ('no', 'none', 'yes', 'gpu'), name + ': --vision states ' + requested +
        '; a profile for a host with a shared vision GPU states the text-only default and lets the '
        'renderer move the encoder onto that card, and a CPU encoder is not what the card is for')
    # The encoder's card is a number in the container's own numbering, and the container numbers the
    # cards it is given in the host's PCI bus order -- the engines that configure themselves from the
    # environment pin CUDA_DEVICE_ORDER=PCI_BUS_ID for their children -- not in the order they are
    # reserved. A host that states its bus order places the shared card at the ordinal its bus holds
    # among them; a host that states none keeps the derivation this has always been, the shared card
    # appended last and numbered len(text_devices), which is right on a host whose shared card is the
    # highest bus of the reserved set. One host serves a solo configuration whose text model takes
    # four cards alongside a paired one whose text model takes two, so the same card is CUDA4 in one
    # container and CUDA2 in the other and a single host integer can never name both: what the host
    # states is the ordering, not an integer. What keeps the encoder off a text card is the require
    # above refusing the shared card as a text-pair member, and this function placing it by that
    # ordering. host.json's vision_cuda_device stays the documentary solo number a person reads when
    # they look at the host; nothing here obeys it, so it can never be wrong in a way that moves the
    # encoder.
    ordered = reserved_cuda_order(host, text_devices, vision)
    index = ordered.index(vision)
    stated = host.get('vision_cuda_device')
    require(stated is None or type(stated) is int, name +
        ': vision_cuda_device, if a host states it at all, is an int. It documents the index the '
        'solo configuration numbers the shared vision GPU at; the encoder is placed by the ordering '
        'computed above, so a host stating a string is a typo, not a placement decision.')
    # An operator who states --vision gpu has chosen the GPU encoder for the card being placed here,
    # and a card under the engine's own reader rule (the CPU reader under 24 GB of VRAM) would
    # otherwise get the CPU encoder; that choice is kept. The text-only default and --vision yes
    # leave the reader to the engine's own rule for the card it finds.
    environment[engine['environment']['--vision']] = 'gpu' if requested == 'gpu' else 'yes'
    environment[device_variable] = str(index)
    return [*text_devices, vision], index


def engine_dynamic_vision(name, engine, options):
    """Whether this environment engine runs its encoder inside the text process.

    Dynamic vision is a property of the engine adapter, not of the host's shared vision card.  The
    declaration is deliberately explicit: an engine with a sidecar projector must keep the
    ``--vision-device`` path above, while an in-engine encoder has no sidecar device to place.
    """
    mode = engine.get('vision_mode')
    if mode is None:
        return False
    require(mode == 'dynamic', name + ': unsupported vision_mode ' + str(mode))
    require(engine['environment'].get('--vision') is not None,
        name + ': dynamic in-engine vision requires a --vision environment mapping')
    require(engine['environment'].get('--vision-device') is None,
        name + ': dynamic in-engine vision must not declare a sidecar --vision-device')
    requested = str(options.get('--vision', 'off')).lower()
    require(requested in ('off', 'none', 'dynamic'), name + ': --vision states ' + requested +
        '; an in-engine dynamic adapter accepts off, none, or dynamic')
    return requested == 'dynamic'


def dynamic_vision_placement(host, definition, options):
    """The main text card used by an in-engine dynamic encoder.

    Basalt numbers the cards in ``--gpu`` within ``CUDA_VISIBLE_DEVICES``; the first one is the
    main card.  Require the option to name exactly the selected text cards, so a render cannot
    silently publish a different card from the one the engine will load.
    """
    text = text_gpus(host, definition)
    raw = str(options.get('--gpu', ''))
    parts = [part.strip() for part in raw.split(',')]
    require(parts and all(part.isascii() and part.isdigit() for part in parts),
        definition['id'] + ': dynamic in-engine vision requires an explicit numeric --gpu list')
    indices = [int(part) for part in parts]
    require(len(indices) == len(set(indices)) and set(indices) == set(range(len(text))),
        definition['id'] + ': dynamic in-engine vision --gpu must name each selected text card once')
    names = gpu_names(host, definition)
    main = indices[0]
    return {
        'vision_gpu_uuid': text[main],
        'vision_device': f'CUDA{main}',
        'vision_gpu_name': names[main] if main < len(names) else None,
        # The encoder shares the main text card with the language model.  It is exclusive only
        # when the whole configuration is exclusive, just as for a sidecar on a dedicated card.
        'vision_gpu_shared': not is_exclusive(definition),
    }


SAMPLING_PRESETS = ('off', 'thinking', 'instruct')


def engine_sampling_preset(name, engine, options):
    """What a request that sends no sampling of its own gets, checked against what the image can say.

    The engine's own default is greedy - serve/server.py says so in its own words - and its setup
    never writes the run config's optional sampling block, so the only way a routed client that
    omits sampling gets anything else is a preset the profile states and this house's entry point
    writes into that config on every start. A preset is a name and not a set of numbers, because the
    engine refuses to start on a sampling value it does not understand, and for an exclusive model
    a config it refuses is nothing serving; the numbers behind the names live in the entry point,
    next to the code that writes them. An engine whose image runs upstream's entry point has no map
    entry for this argument at all, and such a profile is refused here rather than rendered into a
    variable nothing reads.
    """
    if engine['environment'].get('--sampling') is None:
        return
    preset = str(options.get('--sampling', 'off'))
    require(preset in SAMPLING_PRESETS, name + ': --sampling states ' + preset + '; the presets are '
        + ', '.join(SAMPLING_PRESETS) + '. The numbers behind a preset belong to the image and not '
        'to a profile, because the engine will not start on a sampling value it does not understand')


TOOL_CALL_RECOVERY_VALUES = ('off', 'on')


def engine_tool_call_recovery(name, engine, options):
    """Whether a declared tool's call written beside the template's form is still a call.

    Same shape as the sampling preset above and for the same two reasons. The engine's own default is
    off - serve/server.py reads the run config's top-level key and defaults it to false, and setup.py
    never writes it - so the only way this house's agent gets the other answer is a switch the profile
    states and this house's entry point writes on every start. And the value is one of two words
    rather than anything a profile can think of, because serve/server.py raises SystemExit unless that
    key is a JSON boolean: for an exclusive model, a value the engine will not read is nothing
    serving. An engine whose image runs upstream's entry point maps this argument to no variable at
    all, and a profile that states it there is refused when it renders.
    """
    if engine['environment'].get('--tool-call-recovery') is None:
        return
    stated = str(options.get('--tool-call-recovery', 'off'))
    require(stated in TOOL_CALL_RECOVERY_VALUES, name + ': --tool-call-recovery states ' + stated
        + '; the values are ' + ', '.join(TOOL_CALL_RECOVERY_VALUES) + '. The engine reads a JSON true '
        'or false for this key and refuses to start on anything else, which is why a profile states '
        'one of two words and never a value of its own')


CACHE_BUDGET_OFF = 'off'


def engine_reasoning_close_retry(name, engine, options):
    """A single continuation after a reasoning-only stop, on a verified overlay image.

    The currently pinned overlays predate this setting. Mapping a variable alone would silently
    promise recovery on those images, so an explicit setting also requires a rebuild receipt tied
    to the image identity. Absence leaves existing launches byte-identical; the new overlay removes
    a stale workspace key on absence as well as on off.
    """
    flag = '--reasoning-close-retry'
    if flag not in options:
        return
    stated = options[flag]
    require(type(stated) is str and stated in ('on', 'off'),
        name + ': --reasoning-close-retry must be on or off')
    receipt = engine.get('reasoning_close_retry', {})
    require(bool(receipt.get('image_id')) and receipt['image_id'] == engine.get('image_id'),
        name + ': --reasoning-close-retry requires a rebuilt overlay image and a matching '
        'reasoning_close_retry.image_id receipt; the existing image does not support this setting')


def engine_conversation_cache(name, engine, options):
    """Whether a conversation that comes back is read again from the start, and what it may spend.

    Two arguments carry the decision and two refine it. The budget is `off` (the engine's own default,
    which re-prefills every returning conversation) or an amount of MiB of host RAM to park
    conversations in; the floor is the RAM the cache must never park beneath, and it is required
    whenever the budget is a number, because this workspace keeps a 32.93 GiB page-locked expert
    complement on the same RAM and a cache that outbids it pays in page faults on the serving path.
    Slots and minimum tokens refine a cache that is on and are refused on one that is off, where they
    are a statement about nothing; unstated, the entry point writes the engine's own defaults, so an
    older profile's number cannot survive a switch in silence. Checked here rather than at boot for
    the standing reason: an exclusive model whose engine refuses to start is nothing serving, and
    a drain already spent cannot be unspent.
    """
    if engine['environment'].get('--conversation-cache-mib') is None:
        return
    budget = str(options.get('--conversation-cache-mib', CACHE_BUDGET_OFF))
    require(budget == CACHE_BUDGET_OFF or (budget.isdigit() and int(budget) > 0),
        name + ': --conversation-cache-mib states ' + budget + '; it is ' + CACHE_BUDGET_OFF +
        ' or an amount of MiB in whole numbers. Zero is not a small cache: the engine reads 0 as off, '
        'and a profile that means off says ' + CACHE_BUDGET_OFF)
    floor = str(options.get('--conversation-cache-min-free-mib', ''))
    if budget == CACHE_BUDGET_OFF:
        for key in ('--conversation-cache-slots', '--conversation-cache-min-tokens'):
            require(key not in options, name + ': ' + key + ' refines a conversation cache this '
                'configuration has switched off; state a budget before a refinement')
        return
    require(floor.isdigit() and int(floor) > 0, name +
        ': --conversation-cache-mib ' + budget + ' states a budget and no --conversation-cache-min-free-mib '
        'to park nothing beneath. The engine defaults it, and this house does not take that default '
        'beside a 32.93 GiB page-locked expert complement')
    for key in ('--conversation-cache-slots',):
        stated = str(options.get(key, ''))
        require(stated == '' or (stated.isdigit() and int(stated) > 0),
            name + ': ' + key + ' states ' + stated + '; it is a whole number of conversations')
    stated = str(options.get('--conversation-cache-min-tokens', ''))
    require(stated == '' or stated.isdigit(), name +
        ': --conversation-cache-min-tokens states ' + stated + '; it is a whole number of tokens, '
        'and 0 is the engine\'s own answer (park any conversation)')


def engine_ple_table(name, engine, options, artifacts):
    """Which file the n-gram table is read from, or nothing at all.

    The engine reads this table off the SSD on the CPU path at some tens of thousands of rows a second
    and never streams it to a card, so a wider table is the one accuracy purchase on a box at
    `pcie_frac 0.22` that does not go through the expert streaming that cost UD-Q4_K_XL 7-15% of decode
    and this house's STRATA_HC_Q8 trial 15% of prefill. `off` leaves the key unwritten, which at three
    shards means setup.py reads the table out of the shard Unsloth put it in, at that file's own
    quantization. A path is checked against the mounts this profile declares, for the same reason the
    model path is: a table named that nothing mounts is a boot that either does not happen or happens
    with layer one's PLE silently skipped, and a silently skipped layer is the failure this house's
    entry point exists to refuse.
    """
    if engine['environment'].get('--ple-gguf') is None:
        return
    stated = str(options.get('--ple-gguf', 'off'))
    if stated == 'off':
        return
    targets = [artifact['target'] for artifact in artifacts]
    require(stated in targets, name + ': --ple-gguf states ' + stated + ', which is not one of the '
        'mounts this configuration declares (' + ', '.join(targets) + '). The table is a file like the '
        'model is a file: it arrives as a declared artifact, so that a profile naming a table nothing '
        'downloaded fails when it renders and not when the engine starts')


def positive_decimal(value):
    # Digits with at most one point and more than zero -- the shape a rope scale takes. Every other
    # argument validator in this file is isdigit()/positive-int; a rope scale is the first float the
    # house states, so it gets its own check rather than an isdigit that would refuse '2.0'.
    if re.fullmatch(r'[0-9]*\.?[0-9]+', value) is None:
        return False
    try:
        return float(value) > 0
    except ValueError:
        return False


ROPE_SCALINGS = ('yarn', 'linear', 'none', 'off')


def engine_rope_scaling(name, engine, options, context_tokens):
    """Which position ring a session is read through, and why a window past 262,144 has to say so.

    The Qwen3.8 pack is trained to 262,144 and carries no rope scaling of its own; a wider window is
    YaRN interpolation and nothing else. A profile states --rope-scaling (yarn|linear) with a positive
    --rope-scale, and yarn names the trained window it stretches with --yarn-orig-ctx; the entry point
    writes the engine arguments (facts 5/6 write-all-or-remove-all shape, so a wider profile's ring
    cannot survive a switch back to its 256K sibling in silence), and the engine fixes the ring at
    startup because cached keys are post-RoPE. Checked here rather than at boot for the standing
    reason: yarn without a scale, or a scale that is not a positive number, or a yarn window that does
    not exceed the trained one, is an engine that refuses to start -- and for an exclusive model
    that is nothing serving on a drain already spent. A float validator lives here now too, because
    --rope-scale is the first decimal the house states and every other argument is an integer.
    """
    if engine['environment'].get('--rope-scaling') is None:
        return
    stated = str(options.get('--rope-scaling', 'none'))
    require(stated in ROPE_SCALINGS, name + ': --rope-scaling states ' + stated + '; the values are '
        + ', '.join(ROPE_SCALINGS) + '. A geometry the engine has never heard of is a crash loop, so a '
        'profile states one of these words and never a value of its own')
    if stated in ('none', 'off'):
        for key in ('--rope-scale', '--yarn-orig-ctx'):
            require(key not in options, name + ': ' + key + ' refines a rope scaling this '
                'configuration has switched to ' + stated + '; state a ring before its numbers')
        return
    scale = str(options.get('--rope-scale', ''))
    require(scale != '' and positive_decimal(scale), name + ': --rope-scaling ' + stated +
        ' states no positive --rope-scale to go with it. The scale is the statement; the scaling name '
        'only says which interpolation reads it, and leaving it to the engine default is how a window '
        'gets a ring nobody named')
    if stated == 'yarn':
        orig = str(options.get('--yarn-orig-ctx', ''))
        require(orig != '' and orig.isdigit() and int(orig) > 0, name +
            ': --rope-scaling yarn states no positive --yarn-orig-ctx. YaRN needs to know which '
            'trained window it is stretching, and the engine argument\'s own default is a number to '
            'be stated, not assumed')
        require(int(context_tokens) > int(orig), name + ': --rope-scaling yarn on a ' +
            str(context_tokens) + '-token window with --yarn-orig-ctx ' + orig + ' does not stretch '
            'anywhere: the engine refuses a YaRN window that does not exceed the trained one it scales')


def engine_of(shared, name, definition):
    """The engine a body names, refused when this machine's shared.json does not define it.

    A configuration body is a file a machine wrote, and its engine is a name into the definitions the
    source ships. A body naming an engine the machine has never had is a mistake in the machine's own
    file, so every surface that reads one says which body and which name. A KeyError out of a renderer
    is what a hand-edited file gets otherwise, and it names neither.
    """
    if '_plan' in definition:
        return definition['_engine']
    require(definition['engine'] in shared['engines'], name + ': unknown engine ' + str(definition['engine']))
    return shared['engines'][definition['engine']]


def engine_interface(engine):
    """How a backend takes its configuration: the llama.cpp argument vector, or a declared

    Every engine in this house so far is llama.cpp: it is configured by a long argv, its shared
    argument vocabulary in shared.json, and a fixed set of flags the controller and the router
    policy read out of it. An engine that configures itself from the environment (Strata's
    container entrypoint reads env variables and writes its own config file) declares
    "interface": "environment" plus the argument-to-variable map, and is then rendered from its
    own profile arguments alone: the llama.cpp vocabulary does not apply to it, and neither do the
    llama.cpp-only catalog fields the controller used to insist on. The llama.cpp path is
    untouched by this: an engine without an interface is rendered exactly as before.
    """
    interface = engine.get('interface', 'argv')
    require(interface in ('argv', 'environment'), 'Unknown engine interface: ' + str(interface))
    if interface == 'environment':
        require(isinstance(engine.get('environment'), dict) and engine['environment'],
            'An environment-configured engine must map its arguments to environment variables')
    return interface


def merge_settings(base, override):
    """Layer container settings on top of the ones they inherit, so an override may name part of a block.

    Dict values are merged key by key and everything else is replaced whole: a profile that adds one
    ulimit must not have to restate the ones it inherits, and a list such as tmpfs, a command or a
    mount list is the profile's own, never appended to the defaults.
    """
    merged = copy.deepcopy(base)
    for key, value in copy.deepcopy(override).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_settings(merged[key], value)
        else:
            merged[key] = value
    return merged


# Every rendered service carries these. They are how a backend runs here rather than what it serves:
# never pulled at deploy time, restarted under it, given a real pid one, kept to its own log files and
# core-dump limits, and watched by a healthcheck. The controller's drift check reads most of them
# directly, so a service rendered without one is a configuration bug that has to surface as a
# configuration error - not as a KeyError partway through a profile switch.
CONTAINER_CONTRACT = ('pull_policy', 'entrypoint', 'restart', 'read_only', 'init', 'ulimits',
    'healthcheck', 'logging')


def require_container_contract(service, cfg):
    missing = [key for key in CONTAINER_CONTRACT if cfg.get(key) is None]
    require(not missing, 'Service {} is missing container settings: {}'.format(service, ', '.join(missing)))


# Run in the model image before its original entrypoint. The source stays a read-only
# bind. Only the table goes into tmpfs. Other weight files are nested bind mounts.
STAGE_PLE = """import os, shutil, sys
from pathlib import Path
target = Path(os.environ['PLE_GGUF'])
if not any(line.split()[1:3] == ['/weights', 'tmpfs'] for line in Path('/proc/mounts').read_text().splitlines()):
    sys.exit('Missing PLE tmpfs')
if Path('/sys/fs/cgroup/memory.swap.max').read_text().strip() != '0':
    sys.exit('PLE staging requires a container with swap disabled')
with open('/run/ai-runtime-ple.gguf', 'rb') as source, target.open('xb') as dest:
    shutil.copyfileobj(source, dest, 8 * 1024 * 1024)
    os.fchmod(dest.fileno(), 0o444)
os.execvp(sys.argv[1], sys.argv[1:])
"""


def stage_ple(name, definition, cfg):
    target = cfg['environment']['PLE_GGUF']
    require(Path(target).parent == Path('/weights') and Path(target).name not in ('', '..'),
        name + ': ple_tmpfs requires a table directly under /weights')
    require(cfg.get('mem_limit') and cfg['mem_limit'] == cfg.get('memswap_limit'),
        name + ': ple_tmpfs requires matching mem_limit and memswap_limit')
    require(not any(t.split(':')[0] == '/weights' for t in cfg.get('tmpfs', [])),
        name + ': duplicate /weights tmpfs')
    source = '/run/ai-runtime-ple.gguf'
    require(all(v['target'] not in (source, '/weights') for v in cfg['volumes']),
        name + ': PLE staging mount conflict')
    mount = next(v for v in cfg['volumes'] if v['target'] == target)
    size = next(a['bytes'] for a in definition['artifacts'] if a['target'] == target)
    mount['target'] = source
    # Leave space for the empty mount points of the other shards.
    mib = (size + 2**20 - 1) // 2**20 + 16
    cfg['tmpfs'] = [*cfg.get('tmpfs', []), f'/weights:rw,nosuid,nodev,noexec,size={mib}m']
    cfg['entrypoint'] = ['python3', '-I', '-c', STAGE_PLE, *cfg['entrypoint']]


def environment_service(name, definition, engine, shared, host, root, ctx, slots, exclusive,
        aliases=None):
    """One service, its catalog entry, and its mounts for an engine configured from the environment.

    The profile still states its settings in the house's "--flag value" form, so a profile reads the
    same whichever engine it selects and the same validation applies; the engine entry says which
    variable each flag becomes. Only flags the engine maps reach the container, and a mapped flag
    whose value the renderer cannot state as a string is a refusal rather than a silent drop.
    """
    options = dict(definition['arguments'])
    order = list(definition['argument_order'])
    require(len(order) == len(set(order)) and set(order) == set(options),
        name + ': argument_order must contain every effective argument exactly once')
    environment = {}
    model_argument = engine.get('model_argument', '--model')
    for key in order:
        value = options[key]
        require(isinstance(value, (str, int, float)) or value is True, name + ': invalid engine argument ' + key)
        variable = engine['environment'].get(key)
        if variable is None:
            # Two arguments are not settings the engine is told about directly: --alias is this
            # house's discovery name, and the model path becomes a variable only as the folder
            # derived from it, so a mount and an engine setting cannot disagree about which
            # revision is being served.
            require(key in ('--alias', model_argument), name + ': argument ' + key +
                ' has no environment variable in engine ' + definition['engine'] +
                ('; only an image that carries this house\'s entry point can be told this, because it '
                 'is written into the engine\'s own run config and not passed to the engine, so a '
                 'profile that states it does not roll back to an image without that entry point '
                 'until this line is dropped'
                 if key in ('--sampling', '--tool-call-recovery', '--reasoning-close-retry', '--conversation-cache-mib',
                            '--conversation-cache-min-free-mib', '--conversation-cache-slots',
                            '--conversation-cache-min-tokens', '--ple-gguf',
                            '--rope-scaling', '--rope-scale', '--yarn-orig-ctx') else ''))
            continue
        require(variable not in environment, name + ': two arguments map to ' + variable)
        environment[variable] = '' if value is True else str(value)
    engine_sampling_preset(name, engine, options)
    engine_tool_call_recovery(name, engine, options)
    engine_reasoning_close_retry(name, engine, options)
    engine_conversation_cache(name, engine, options)
    engine_ple_table(name, engine, options, definition['artifacts'])
    engine_rope_scaling(name, engine, options, ctx)
    model_target = options[model_argument]
    require(model_target in [a['target'] for a in definition['artifacts']],
        name + ': the model argument must reference a declared artifact mount')
    split_model = re.fullmatch(r'(.+)-(\d{5})-of-(\d{5})\.gguf', model_target.rsplit('/', 1)[-1])
    if '_plan' in definition and not split_model:
        require(model_target.endswith('.gguf') and '-of-' not in Path(model_target).name,
                'Prepared model must be a GGUF file or a full GGUF shard set')
    else:
        require(split_model is not None, name + ': an environment-configured model must be a GGUF shard set')
        prefix, first, total = split_model.groups()
        require(int(first) == 1 and 0 < int(total) <= 99999, 'Split model must start at shard one')
        require(all(f'{prefix}-{i:05d}-of-{total}.gguf' in
            [a['target'].rsplit('/', 1)[-1] for a in definition['artifacts']] for i in range(1, int(total) + 1)),
            'Split model is missing a declared shard mount')
    # Where the engine looks for GGUF files it already has: the folder holding the shards. It is
    # derived from the model path instead of being written twice, so the mount and the engine can
    # not disagree about which revision is being served.
    if engine.get('model_directory'):
        environment[engine['model_directory']] = model_target.rsplit('/', 1)[0]
    if engine.get('context_environment'):
        environment[engine['context_environment']] = str(ctx * slots)
    text_devices = text_gpus(host, definition)
    mounts, targets = [], {}
    for artifact in definition['artifacts']:
        relative = Path(artifact['path'])
        require(not relative.is_absolute() and '..' not in relative.parts, 'Artifact path escapes model root')
        require(len(artifact['sha256']) == 64 and all(c in '0123456789abcdef' for c in artifact['sha256']),
            'Invalid artifact SHA-256')
        source = str(root / relative)
        require(artifact['target'] not in targets, 'Duplicate artifact mount')
        targets[artifact['target']] = source
        mounts.append({'type': 'bind', 'source': source, 'target': artifact['target'],
            'read_only': True, 'bind': {'create_host_path': False}})
    workspace = definition.get('workspace')
    if workspace:
        relative = Path(workspace['path'])
        require(not relative.is_absolute() and '..' not in relative.parts and relative.parts,
            'Workspace path escapes model root')
        require(workspace['target'].startswith('/') and workspace['target'] != '/',
            'Workspace mount target must be an absolute path')
        mounts.append({'type': 'bind', 'source': str(root / relative), 'target': workspace['target'],
            'read_only': False, 'bind': {'create_host_path': False}})
    # Three layers deep-merged, in this order: the house defaults, what this engine narrows, what the
    # profile states. Replace-semantics here is the trial's first switch failure - an engine entry that
    # declared only its entrypoint, root, ulimits and healthcheck silently arrived with no restart
    # policy, no init, no logging and no pull policy, and the observer crashed on the missing key.
    cfg = merge_settings(shared['container_defaults'], engine.get('container_defaults', {}))
    cfg = merge_settings(cfg, definition['container'])
    require('REASONING_CLOSE_RETRY' not in cfg.get('environment', {}), name +
        ': state --reasoning-close-retry in arguments, not REASONING_CLOSE_RETRY in container.environment')
    # What the profile states about the environment comes first: the engine's own settings are the
    # rendered ones and win, so a profile cannot accidentally overwrite a derived variable.
    environment = {**cfg.get('environment', {}), **environment}
    if host.get('backend_address') and 'STRATA_ALLOWED_HOSTS' in environment:
        # The published LAN address is also the HTTP Host header the remote router sends.
        # Keep the engine's DNS-rebinding protection, adding only this deployment's address.
        allowed = [h.strip() for h in environment['STRATA_ALLOWED_HOSTS'].split(',') if h.strip()]
        address = backend_bind_address(host)
        if address not in allowed:
            allowed.append(address)
        environment['STRATA_ALLOWED_HOSTS'] = ','.join(allowed)
    plan = definition.get('_plan')
    if plan:
        reserved, vision_index = plan['reserved'], plan['vision_index']
        if vision_index is not None:
            environment['VISION_DEVICE'] = str(vision_index)
    else:
        reserved, vision_index = engine_vision_gpu(name, host, engine, options, environment, text_devices)
    dynamic = engine_dynamic_vision(name, engine, options)
    # The engine numbers the cards it is given, so two statements in a profile are statements about
    # how many cards this machine has: which ones the language model runs on (`--gpus`) and which ones
    # the container can see. Both are checked against what the host can actually place, because a
    # four-card launch rendered onto a two-card host is otherwise a container of two cards whose engine
    # was told to use four -- and that boot fails after the drain, on a machine that was serving.
    # The container numbers the cards it is given in the host's bus order (reserved_cuda_order), so
    # with the shared card reserved the text cards' ordinals are wherever their buses fall beside it
    # and not automatically 0..len-1; a host that states no bus order keeps the derivation, where the
    # shared card is appended last and the text cards are 0..len-1.
    if plan:
        text_indices = [str(i) for i in plan['indices']]
    elif vision_index is not None:
        ordered = reserved_cuda_order(host, text_devices, host['vision_gpu_id'])
        text_cards = set(text_devices)
        text_indices = [str(index) for index, gpu in enumerate(ordered) if gpu in text_cards]
    else:
        text_indices = [str(index) for index in range(len(text_devices))]
    if '--gpus' in options:
        require([item.strip() for item in str(options['--gpus']).split(',')] == text_indices, name +
            ': --gpus must name the text cards in the order this host can place them, as '
            + ','.join(text_indices) + '. A configuration places its model on the cards the host has; '
            'a host with fewer cards runs the configurations written for fewer cards')
    visible = environment.get('CUDA_VISIBLE_DEVICES')
    if visible is not None:
        require([item.strip() for item in str(visible).split(',')] == text_indices, name +
            ': the container-visible GPU list must state the text cards as ' + ','.join(text_indices) +
            '; the shared vision GPU is placed by the renderer, being a fact of the host')
    if vision_index is not None or plan:
        # Indices rather than UUIDs, because that is what this engine is addressed in: the encoder is
        # placed by the same numbering, so the profile's `--gpus` keeps naming the text cards wherever
        # the host's bus order puts them.
        environment['CUDA_VISIBLE_DEVICES'] = ','.join(str(index) for index in range(len(reserved)))
    cfg.update(image=engine['tag'], container_name=definition['container_name'], command=[],
        environment=environment, volumes=mounts,
        ports=[f"{backend_bind_address(host)}:{definition['host_port']}:8080"],
        deploy={'resources': {'reservations': {'devices': [{
            'driver': 'nvidia', 'device_ids': reserved, 'capabilities': ['gpu']}]}}})
    # The house default is the deployment user, which can write the workspace and the model files but
    # nothing inside a prebuilt image. An engine that installs into its own virtualenv on first start
    # therefore says so on its engine entry, and gets the user the image was built for instead. It is
    # stated on the engine and not inferred from the interface, because it is a property of what is
    # baked into the image, and it is a wider grant: the container runs with that image's privileges.
    if engine.get('runs_as_image_user'):
        cfg.pop('user', None)
    else:
        cfg['user'] = f"{host['uid']}:{host['gid']}"
    require(cfg.get('read_only') is False,
        name + ': an environment-configured engine writes its own configuration and needs a writable root')
    require(cfg.get('environment', {}).get('CUDA_VISIBLE_DEVICES'),
        name + ': the container-visible GPU list must be stated, since the engine numbers cards itself')
    entry = {**copy.deepcopy(shared['catalog_defaults']), **copy.deepcopy(definition['catalog']),
        'backend_url': advertised_backend_url(host, definition)}
    # Same rule as the llama.cpp path: the router never infers this from a model name.
    require(type(entry['capability_profile'].get('nsfw')) is bool,
        name + ': capability_profile.nsfw must be declared true or false')
    declares_vision = list(entry['input_modalities']) == ['text', 'image']
    require(declares_vision == (entry['capability_profile'].get('vision') is True),
        name + ': input_modalities and capability_profile.vision must agree')
    entry.update(model=options['--alias'], context_length=ctx,
        total_context_length=ctx * slots, max_active_requests=slots, gpu_uuids=text_devices,
        model_path=targets[model_target], backend_revision=engine['revision'],
        display_name=display_name(definition, aliases, host), gpu_names=gpu_names(host, definition),
        source='local-ai-runtime', updated_at=None)
    # What the profile declares is what this configuration is for; what the host has is what it
    # delivers, and the router is published the second. A profile that promises pictures on a host
    # with no vision GPU serves text, exactly as a projector stays on the CPU there.
    if vision_index is not None:
        entry.update(gpu_uuids=reserved, text_gpu_uuids=text_devices,
            vision_gpu_uuid=plan['vision'] if plan else host['vision_gpu_id'], vision_device=f'CUDA{vision_index}',
            vision_gpu_shared=plan['shared'] if plan else not exclusive,
            # What this container was actually told, in the notation it was told it in. This engine is
            # addressed by index, so its visible list is indices and the encoder's number is a position
            # in it; the argument-vector path exports UUIDs and publishes those. Publishing UUIDs here
            # would state an order the container does not use.
            cuda_visible_devices=environment['CUDA_VISIBLE_DEVICES'],
            vision_gpu_name=plan['vision_name'] if plan else host.get('vision_gpu_name'), mmproj_offload='gpu',
            input_modalities=['text', 'image'])
        entry['capability_profile']['vision'] = True
    elif dynamic:
        # Dynamic vision lives in the text engine.  There is no separate encoder reservation and no
        # shared vision card to lend; publish the main text card instead of the host's utility card.
        entry.update(gpu_uuids=text_devices, text_gpu_uuids=text_devices,
            cuda_visible_devices=environment['CUDA_VISIBLE_DEVICES'], mmproj_offload='gpu',
            vision_mode='dynamic', input_modalities=['text', 'image'],
            **dynamic_vision_placement(host, definition, options))
        entry['capability_profile']['vision'] = True
    else:
        entry.update(mmproj_offload='none', input_modalities=['text'])
        entry['capability_profile']['vision'] = False
    if exclusive:
        entry['exclusive'] = True
    require_open_generation_policy(name, entry)
    return cfg, entry, mounts, targets, reserved, text_devices


def profile_summary(config_dir, name, shared, host=None, aliases=None):
    """Public facts about one profile, derived without Docker, network, or artifact I/O.

    Host paths, mount targets, and artifact checksums are deliberately absent: this is
    published by the status API for every configuration, including ones that
    are not running.
    """
    definition = profile_body(config_dir, host, name)
    require(definition.get('id') == name, name + ': profile file id differs from its filename')
    engine = engine_of(shared, name, definition)
    tokens = definition['context_tokens']
    require_router_context(tokens)
    # The shared llama.cpp vocabulary says nothing about an engine that configures itself from the
    # environment, so it is only merged for the engines that actually receive it.
    options = {**shared['arguments'], **definition['arguments']} if engine_interface(engine) == 'argv' \
        else dict(definition['arguments'])
    dynamic = engine_dynamic_vision(definition['id'], engine, options)
    dynamic_placement = dynamic_vision_placement(host, definition, options) if dynamic else {}
    models = [model_summary(config_dir, model, shared, host, aliases)
        for model in models_of(config_dir, definition, host)]
    return {'profile': definition['id'],
        'models': models,
        'service_ids': sorted({sid for model in models for sid in model['service_ids']}),
        'display_name': display_name(definition, aliases, host),
        'default_name': default_name(definition, host),
        **({'alias': aliases[model_id(definition)]}
            if (aliases or {}).get(model_id(definition)) else {}),
        'model': model_id(definition), 'context_tokens': tokens, 'engine': definition['engine'],
        'engine_tag': engine['tag'], 'backend_revision': engine['revision'],
        'gpu_group': definition['gpu_group'], 'gpu_names': gpu_names(host, definition),
        **({'text_gpu_uuids': definition['text_gpu_uuids']} if 'text_gpu_uuids' in definition else {}),
        **({'vision_gpu_uuid': definition['_plan']['vision'],
            'vision_gpu_shared': definition['_plan']['shared'],
            'recipe': {'quantization': options['--quant'], 'kv': options['--kv'],
                       'split': options['--layer-split'], 'draft': definition['_plan']['draft'],
                       'engram': definition['_plan']['engram']}} if '_plan' in definition else {}),
        **dynamic_placement,
        # The service IDs of the model this configuration is named after. `service_ids` above is the
        # whole configuration; this is the one half of it, and both are published because "what would
        # answer" is a different question from "what is loaded" and neither answers the other.
        'model_service_ids': sorted(definition['catalog'].get('aliases', [])),
        # Whether a switch to this configuration would put anything on the shared vision card, which
        # is what the page needs to draw that card's owner before the switch happens. Declared twice
        # on purpose, the way `render` reads it: a llama.cpp profile says so by shipping a projector,
        # an environment-configured engine by claiming images as an input modality. And a host with no
        # vision card has none, however the profile feels about it.
        'vision_gpu': bool(dynamic_placement) if dynamic else (
            bool(definition['_plan']['vision']) if '_plan' in definition else bool(host and host.get('vision_gpu_id') and (
                options.get('--mmproj') or 'image' in definition['catalog'].get('input_modalities', [])))),
        'exclusive': is_exclusive(definition), 'parallel_slots': definition.get('parallel_slots', 1),
        **({'variant_label': definition['variant_label']} if definition.get('variant_label') else {})}


def available_profiles(config_dir, host=None, aliases=None):
    """The configurations this host can select, each with the models it loads.

    The host is not a display nicety. A row on the status page is read as a decision the operator
    could make, and on a machine with one GPU pair the configurations of a four-GPU machine are not
    decisions it can make at all -- they would refuse their own selection. `host=None` asks for the
    whole registry, which is what a revision-wide check wants and what a host whose private settings
    name no machine still sees.
    """
    config_dir = Path(config_dir)
    shared = read(config_dir / 'shared.json')
    require(shared['schema_version'] == 2, 'Unsupported configuration version')
    return {'selectable': [profile_summary(config_dir, name, shared, host, aliases)
        for name in configurations_for(config_dir, host)]}


def models_of(config_dir, definition, host=None):
    """The models a configuration loads, in the order it names them.

    A configuration is the decision about which models run on this machine and which of its cards they
    run on, so it says so in one list: one entry for a machine that runs one model, two or more when
    the cards are divided between them. Nothing in this function knows what a configuration is
    *supposed* to load -- there is no default second half of a pair, and a file that names one model
    means one model.

    A profile with no list is a model on its own, which is what the files named by a list are. The
    bodies it reads are the machine's own, which is why the home is derived from the host that owns them.
    """
    config_dir = Path(config_dir)
    if '_services' in definition:
        return definition['_services']
    names = definition.get('models')
    if names is None:
        require(definition['id'] not in machine_registry(config_dir, host)['selectable'], definition['id']
            + ': a configuration must name the models it loads ("models": ["…"])')
        return [definition]
    require(isinstance(names, list) and names and all(isinstance(n, str) and n.strip() for n in names),
        definition['id'] + ': "models" must be a non-empty list of profile ids')
    require(len(set(names)) == len(names), definition['id'] + ': loads '
        + ', '.join(sorted(n for n in names if list(names).count(n) > 1)) + ' twice')
    require(definition['id'] in names, definition['id'] + ': a configuration must name itself among the '
        'models it loads -- this file is both the decision and one of the things decided')
    found = []
    for name in names:
        model = profile_body(config_dir, host, name)
        require(model.get('id') == name, name + ': profile file id differs from its filename')
        if name != definition['id']:
            require('models' not in model, name + ' is a configuration and cannot be loaded as a model; '
                + definition['id'] + ' must name the models themselves')
        found.append(model)
    alone = [model['id'] for model in found if is_exclusive(model)]
    if len(found) > 1 and alone:
        require(False, definition['id'] + ': ' + alone[0]
            + ' is exclusive, so no other model can be loaded beside it')
    return found


def model_summary(config_dir, definition, shared, host=None, aliases=None):
    """One model of a configuration: what it is called, where it runs, and how a client asks for it.

    These are the only facts a surface needs to draw a model, and they are read the same way for the
    model a configuration is named after and any other it loads beside it -- which is the whole point:
    a machine that serves two models shows two of these, and neither of them is a footnote.
    """
    engine = engine_of(shared, definition['id'], definition)
    options = {**shared['arguments'], **definition['arguments']} if engine_interface(engine) == 'argv' \
        else dict(definition['arguments'])
    dynamic = engine_dynamic_vision(definition['id'], engine, options)
    dynamic_placement = dynamic_vision_placement(host, definition, options) if dynamic else {}
    return {'model': model_id(definition), 'display_name': display_name(definition, aliases, host),
        'default_name': default_name(definition, host),
        **({'alias': aliases[model_id(definition)]}
            if (aliases or {}).get(model_id(definition)) else {}),
        'context_tokens': definition['context_tokens'],
        'service_ids': sorted(definition['catalog'].get('aliases', [])),
        'gpu_group': definition['gpu_group'], 'gpu_names': gpu_names(host, definition),
        **({'text_gpu_uuids': definition['text_gpu_uuids']} if 'text_gpu_uuids' in definition else {}),
        **({'vision_gpu_uuid': definition['_plan']['vision'],
            'vision_gpu_shared': definition['_plan']['shared'],
            'recipe': {'quantization': options['--quant'], 'kv': options['--kv'],
                       'split': options['--layer-split'], 'draft': definition['_plan']['draft'],
                       'engram': definition['_plan']['engram']}} if '_plan' in definition else {}),
        **dynamic_placement,
        'exclusive': is_exclusive(definition),
        'vision_gpu': bool(dynamic_placement) if dynamic else (
            bool(definition['_plan']['vision']) if '_plan' in definition else bool(host and host.get('vision_gpu_id') and (
                options.get('--mmproj') or 'image' in definition['catalog'].get('input_modalities', []))))}


def offline_services(config_dir, shared, host, loaded, operator_aliases=None):
    """Service IDs this configuration deliberately does not run, so the router can report them as
    temporarily offline rather than unknown.

    The rule is about service IDs: an ID is offline here when some configuration of *this* machine
    publishes it and the models the running configuration loads do not. A configuration that answers
    `nighttime` from a model it loads therefore declares nothing offline, and one that stopped
    offering it does. Which models are loaded is a separate fact, and the services list states it;
    conflating the two is how a status page comes to tell you a model is off while it is answering.

    A model that belongs to another machine publishes nothing here at all, so it makes nothing
    offline: the honest answer for a service this host never offered is that it does not know it,
    not that it is temporarily down.
    """
    config_dir = Path(config_dir)
    shared = read(config_dir / 'shared.json')
    published = {alias for definition in loaded for alias in definition['catalog'].get('aliases', [])}
    # Every service ID this machine's registry offers, whether or not the configuration that offers it
    # is the one running: `nighttime` is offline while a configuration that does not load its model
    # runs, and unknown to a router that never saw it otherwise.
    #
    # Collected per model across every configuration of this host that loads it, because one model id
    # can be loaded by several configurations that publish different IDs (the 256K launch answers
    # `nighttime`; the two-card launch of the same weights does not). The names come from the model's
    # own definition -- an operator's alias above the name the profile states -- and the IDs are the
    # union, so an ID offered only by a configuration that is not running is still reported.
    offline = {}
    for name in configurations_for(config_dir, host):
        definition = profile_body(config_dir, host, name)
        for model in models_of(config_dir, definition, host):
            aliases = [alias for alias in model['catalog'].get('aliases', []) if alias not in published]
            entry = offline.setdefault(model_id(model),
                {**model_summary(config_dir, model, shared, host, operator_aliases), 'aliases': []})
            entry['aliases'] = sorted(set(entry['aliases']) | set(aliases))
    return [{'model': model, 'aliases': entry['aliases'], 'display_name': entry['display_name'],
            'default_name': entry['default_name'],
            **({'alias': entry['alias']} if 'alias' in entry else {}),
            'reason': 'not_loaded_by_this_configuration'}
        for model, entry in offline.items() if entry['aliases']]


def require_open_generation_policy(name, entry):
    """The router contract every served model is published under, whichever engine serves it.

    No server-side output ceiling and no reasoning budget: the controller verifies the live
    backend really runs unbounded, and the router refuses a catalog that narrows either. It reads
    only published catalog fields, so it holds for an engine that is not llama.cpp too.
    """
    require(entry['output_policy'] == 'unrestricted' and entry['default_output_tokens'] is None
        and entry['max_output_tokens'] is None and entry['server_default_output_tokens'] == -1,
        'Catalog must preserve unrestricted output policy')
    require(entry['reasoning_policy']['default_level'] == 'default' and all(
        level.get('default_output_tokens') is None and level.get('max_output_tokens') is None
        and (not level['enabled'] or level['reasoning_budget_tokens'] == -1)
        for level in entry['reasoning_policy']['levels'].values()), 'Catalog reasoning policy differs')


def render(config_dir, host, profile, aliases=None):
    config_dir = Path(config_dir)
    registry = machine_registry(config_dir, host)
    profile = resolve_profile(profile, config_dir, host)
    require(profile in registry['selectable'], unknown_profile(profile, config_dir, host))
    shared = read(config_dir / 'shared.json')
    require(shared['schema_version'] == 2, 'Unsupported configuration version')
    root = Path(host['model_root'])
    require(root.is_absolute() and root != Path('/'), 'Model root must be an absolute non-root directory')
    compose = {'name': shared['backend_project'], 'services': {}, 'networks': {
        'router': {'external': True, 'name': shared['network']}}}
    models, artifacts, manifests, gpu_ids = [], {}, [], []
    selected = profile_body(config_dir, host, profile)
    # Another machine's configuration is refused here and not offered upstream: the registry the
    # status page reads filters the same way, but the switch API, the CLI and a hand-written
    # transaction can all name an id directly, and rendering one onto the wrong hardware is a drain
    # spent on a launch that was measured somewhere else.
    require(belongs_to_host(selected, host), profile + ' is a configuration of '
        + ' or '.join(repr(name) for name in profile_hosts(selected)) + ', and this host is '
        + repr(host_id(host)) + '. Its cards, its memory sizing and its artifacts are that machine\'s; '
        'select a configuration of this host, or state this host on the profile if it really runs here')
    loaded = models_of(config_dir, selected, host)
    for definition in loaded:
        require(belongs_to_host(definition, host), 'Configuration ' + profile + ' loads '
            + definition['id'] + ', and that model belongs to '
            + ' or '.join(repr(name) for name in profile_hosts(definition))
            + ' -- a configuration cannot bring another machine\'s model onto these cards')
    exclusive_profile = is_exclusive(selected)
    for definition in loaded:
        name = definition['id']
        service = service_key(definition)
        engine = engine_of(shared, name, definition)
        if '_plan' not in definition:
            require_engine_architecture(name, host, engine)
        else:
            # Every v2 service already names a verified prepared pack, with no mutable setup pass.
            engine = dict(engine)
            engine.pop('provisioning', None)
        ctx = definition['context_tokens']
        require_router_context(ctx)
        slots = parallel_slots(definition)
        require_ram = definition.get('require_ple_ram', False)
        require(type(require_ram) is bool, name + ': require_ple_ram must be a boolean')
        tmpfs = definition.get('ple_tmpfs', False)
        require(type(tmpfs) is bool and (not tmpfs or require_ram),
            name + ': ple_tmpfs needs require_ple_ram')
        if require_ram:
            require(engine_interface(engine) == 'environment'
                and engine['environment'].get('--ple-gguf') == 'PLE_GGUF'
                and definition['arguments'].get('--ple-gguf') not in (None, '', 'off'),
                name + ': require_ple_ram needs an explicit --ple-gguf table')
        if engine_interface(engine) == 'environment':
            # A non-llama.cpp backend is rendered from its own profile arguments and the engine's
            # variable map: nothing in the llama.cpp vocabulary, its artifact-only mount list, or its
            # per-slot KV flags applies to it, and pretending otherwise would silently drop settings
            # the engine needs. Everything the router and the controller still have to agree on —
            # image identity, mounts, ports, the GPU reservation, the discovery entry — is stated here
            # in the same shape as the llama.cpp path.
            cfg, entry, mounts, targets, devices, text = environment_service(name, definition, engine, shared,
                host, root, ctx, slots, is_exclusive(definition), aliases)
            plan = definition.get('_plan')
            if plan:
                from .recipe import attach
                attach(definition, cfg)
            if require_ram:
                require(cfg['ulimits'].get('memlock') == -1,
                    name + ': require_ple_ram needs unlimited memlock')
                env = cfg['environment']
                require(env.get('STRATA_PLE_AUTO_RAM', '1') == '1',
                    name + ': require_ple_ram conflicts with STRATA_PLE_AUTO_RAM')
                env['STRATA_PLE_AUTO_RAM'] = '1'
                if tmpfs:
                    stage_ple(name, definition, cfg)
            for artifact in [*definition['artifacts'], *(plan['prepared'] if plan else [])]:
                source = str(root / Path(artifact['path']))
                require(source not in artifacts or artifacts[source]['sha256'] == artifact['sha256'],
                        'Conflicting artifact digests for ' + source)
                artifacts[source] = {**artifact, 'source': source}
            gpu_ids.extend(text)
            require_container_contract(service, cfg)
            compose['services'][service] = cfg
            models.append(entry)
            manifests.append({'service': service, 'container_name': cfg['container_name'],
                'engine': copy.deepcopy(engine), 'model_alias': entry['model'], 'context_tokens': ctx,
                'parallel_slots': slots, 'display_name': entry['display_name'],
                'recommended_argv': [], 'recommended_environment': dict(cfg['environment']),
                'gpu_device_ids': devices, 'mounts': mounts})
            if plan:
                manifests[-1]['recipe'] = {k:v for k,v in plan.items() if k != 'prepared'}
            if require_ram:
                manifests[-1]['require_ple_ram'] = True
            continue
        options = {**shared['arguments'], **definition['arguments']}
        require(options.get('--parallel') == '1', name + ': unsupported policy change: --parallel')
        # context_tokens is the per-request (per-slot) window; separate KV per slot sums to the total.
        options.update({'--ctx-size': str(ctx * slots), '--kv-unified-per-slot': str(ctx), '--parallel': str(slots)})
        order = list(definition['argument_order'])
        exclusive = is_exclusive(definition)
        text_devices = text_gpus(host, definition)
        if exclusive:
            cuda_order, vision_device = exclusive_devices(host, options, text_devices)
        else:
            cuda_order = vision_devices(host, definition['gpu_group'], options,
                definition.get('draft_on_vision_gpu') is True, definition.get('text_gpu_uuids'))
            vision_device = 'CUDA' + str(len(text_devices))
        draft_dropped = definition.get('draft_on_vision_gpu') is True and not cuda_order
        if draft_dropped:
            # Without a vision GPU there is no room for this profile's draft: it runs without
            # speculative decoding instead (its own GPUs cannot hold the draft beside the model).
            draft_flags = {key for key in options if key.startswith('--spec-')}
            options = {k: v for k, v in options.items() if k not in draft_flags}
            order = [k for k in order if k not in draft_flags]
        if cuda_order:
            options.pop('--no-mmproj-offload')
            options['--mmproj-offload'] = True
            options['--mmproj-device'] = vision_device
            order[order.index('--no-mmproj-offload')] = '--mmproj-offload'
        require(len(order) == len(set(order)) and set(order) == set(options),
            name + ': argument_order must contain every effective argument exactly once')
        for key, expected in {'--n-predict': '-1', '--reasoning-budget': '-1',
                '--reasoning-effort': 'default', '--parallel': str(slots), '--offline': True}.items():
            require(options.get(key) == expected, name + ': unsupported policy change: ' + key)
        argv = []
        for key in order:
            value = options[key]
            if isinstance(value, list):
                require(key == '--override-tensor' and bool(value) and
                    all(isinstance(v, str) and v and not v.startswith('--') for v in value),
                    'Only --override-tensor accepts a nonempty list of repeated values')
                for item in value:
                    argv.extend([key, item])
                continue
            require(key.startswith('--') and (isinstance(value, str) or value is True), 'Invalid launch argument')
            argv.append(key)
            if value is not True:
                argv.append(value)
        gpu_ids.extend(text_devices)
        devices = [*text_devices, host['vision_gpu_id']] if cuda_order else list(text_devices)
        mounts, targets = [], {}
        draft_target = definition['catalog'].get('mtp', {}).get('artifact_target') if draft_dropped else None
        for artifact in (a for a in definition['artifacts'] if a['target'] != draft_target):
            relative = Path(artifact['path'])
            require(not relative.is_absolute() and '..' not in relative.parts, 'Artifact path escapes model root')
            require(len(artifact['sha256']) == 64 and all(c in '0123456789abcdef' for c in artifact['sha256']),
                'Invalid artifact SHA-256')
            source = str(root / relative)
            require(artifact['target'] not in targets, 'Duplicate artifact mount')
            targets[artifact['target']] = source
            artifacts[source] = {**artifact, 'source': source}
            mounts.append({'type': 'bind', 'source': source, 'target': artifact['target'],
                'read_only': True, 'bind': {'create_host_path': False}})
        cfg = copy.deepcopy(shared['container_defaults'])
        cfg.update(copy.deepcopy(definition['container']))
        cfg.update(image=engine['tag'], container_name=definition['container_name'], command=argv,
            user=f"{host['uid']}:{host['gid']}", volumes=mounts,
            ports=[f"{backend_bind_address(host)}:{definition['host_port']}:8080"],
            deploy={'resources': {'reservations': {'devices': [{
                'driver': 'nvidia', 'device_ids': devices, 'capabilities': ['gpu']}]}}})
        if cuda_order or 'text_gpu_uuids' in definition:
            cfg['environment'] = {**cfg.get('environment', {}),
                'CUDA_VISIBLE_DEVICES': ','.join(cuda_order or text_devices)}
        require(options['--model'] in targets and options['--mmproj'] in targets,
            'Model and projector arguments must reference declared artifact mounts')
        split_model = re.fullmatch(r'(.+)-(\d{5})-of-(\d{5})\.gguf', options['--model'])
        if split_model:
            prefix, first, total = split_model.groups()
            require(int(first) == 1 and 0 < int(total) <= 99999, 'Split model must start at shard one')
            require(all(f'{prefix}-{i:05d}-of-{total}.gguf' in targets for i in range(1, int(total) + 1)),
                'Split model is missing a declared shard mount')
        require_container_contract(service, cfg)
        compose['services'][service] = cfg
        entry = {**copy.deepcopy(shared['catalog_defaults']), **copy.deepcopy(definition['catalog']),
            'backend_url': advertised_backend_url(host, definition)}
        # Router clients select models by this flag ("most capable NSFW model"); every profile
        # states it explicitly, because the router never infers it from a model name.
        require(type(entry['capability_profile'].get('nsfw')) is bool,
            name + ': capability_profile.nsfw must be declared true or false')
        if draft_dropped:
            entry['mtp'] = {'enabled': False}
        # LLM Router admits max_active_requests overlapping requests; every slot has the full window.
        entry.update(model=options['--alias'], context_length=ctx, total_context_length=ctx * slots,
            max_active_requests=slots, gpu_uuids=devices,
            model_path=targets[options['--model']], mmproj_path=targets[options['--mmproj']],
            backend_revision=engine['revision'], fit_target=options['--fit'],
            global_ram_prompt_cache_mib=int(options['--cache-ram']),
            kv_cache={'unified': False, 'key_type': options['--cache-type-k'], 'value_type': options['--cache-type-v']},
            display_name=display_name(definition, aliases, host),
            # Card names of the text GPUs, in the same order as text_gpu_uuids/gpu_uuids; the
            # router publishes names and counts but never UUIDs.
            gpu_names=gpu_names(host, definition),
            source='local-ai-runtime', updated_at=None)
        if cuda_order:
            entry.update(mmproj_offload='gpu', text_gpu_uuids=text_devices,
                vision_gpu_uuid=host['vision_gpu_id'], vision_device=vision_device,
                vision_gpu_shared=not exclusive, cuda_visible_devices=cuda_order,
                vision_gpu_name=host.get('vision_gpu_name'))
        if exclusive:
            entry['exclusive'] = True
        if entry['mtp'].get('enabled'):
            target = entry['mtp'].pop('artifact_target')
            require(target == options['--spec-draft-model'] and target in targets,
                'MTP argument and catalog must reference the same declared artifact')
            entry['mtp']['model_path'] = targets[target]
            entry['mtp'].update(max_draft_tokens=int(options['--spec-draft-n-max']),
                gpu_layers=options['--spec-draft-ngl'], device=options['--spec-draft-device'],
                key_cache_type=options['--spec-draft-type-k'], value_cache_type=options['--spec-draft-type-v'])
        require_open_generation_policy(name, entry)
        models.append(entry)
        manifests.append({'service': service, 'container_name': cfg['container_name'],
            'engine': copy.deepcopy(engine),
            'model_alias': entry['model'], 'context_tokens': ctx, 'parallel_slots': slots,
            'display_name': entry['display_name'], 'recommended_argv': argv,
            'gpu_device_ids': devices, 'mounts': mounts})
    declared = set() if '_services' in selected else {
        gpu for group in text_groups(host) for gpu in gpu_pair(host, group)}
    require(len(gpu_ids) == len(set(gpu_ids)),
        'Backends require one reservation per text GPU; ' + ', '.join(gpu_ids) + ' reserves a card twice')
    if not any('text_gpu_uuids' in model for model in loaded):
        require(set(gpu_ids) == declared, 'The selected configuration reserves ' + str(len(set(gpu_ids)))
            + ' text GPUs and this host declares ' + str(len(declared))
            + '. To leave cards free, specify text_gpu_uuids on the model.')
    catalog = {**copy.deepcopy(models[0]), 'schema_version': 3,
        'default_model': models[0]['model'], 'models': models,
        'configuration': {'id': profile, 'exclusive': exclusive_profile},
        'offline_services': offline_services(config_dir, shared, host, loaded, aliases)}
    bundle = {'schema_version': 1, 'profile': profile, 'compose': compose, 'catalog': catalog,
        'manifest': {'schema_version': 2, 'services': manifests},
        'artifacts': list(artifacts.values())}
    bundle['config_sha256'] = digest(bundle)
    return bundle
