"""The machine a test is asking.

Which configurations exist, what each one launches, and which names have been retired are facts about a
machine, so a test that renders has to say which machine it means. This is the one these suites mean:
the source's `config/` directory, which holds the engines a body may boot and nothing else, and the
configuration bodies themselves in `tests/fixtures/profiles` -- a machine's home in the only sense that
matters to a test, which is that a host states it, reads it, and edits it only where a test says so.
Both fixture machines read that one home, because what separates a machine from another is each body's
own `hosts` line and not a directory per box.

`tests/fixtures/legacy-fingerprints.json` records the host settings a real machine stated at the revision
its pins were cut on. `HOST` is that host with one line added: today a machine also names the directory
it keeps its own configurations in. That line is the whole difference between asking a checkout and
asking a machine, and it is why nothing in these suites renders out of the source tree.

`tree(destination)` puts a machine in a temporary directory, because a refusal worth reaching is a
refusal reached through a file on disk: the same edit applied to a dictionary in memory skips the part of
a rule that lives in how a body is found and read. The copy is a whole machine -- source half and home
half, record included -- so a test never has to remember which of the two it meant to copy.
"""
import copy
import shutil
from pathlib import Path

from runtime.config import machine_registry, read, require
from runtime.system import atomic_json

ROOT = Path(__file__).resolve().parents[1]
# The source's config directory: shared.json with the engines, host.example.json, and no configuration
# bodies, because a configuration is a measurement of one machine and this checkout is not a machine.
CONFIG = ROOT / 'config'
HOME = ROOT / 'tests/fixtures/profiles'


def stating(host, home, **changes):
    """The same machine, keeping its configurations in `home`, with `changes` said about it.

    A host that states no directory of its own is asked a question it cannot answer; every fixture host
    here states one, and a test that copied a machine into a temporary directory re-points it at the copy.
    """
    return {**copy.deepcopy(host), 'profiles_dir': str(Path(home)), **changes}


HOST = stating(read(ROOT / 'tests/fixtures/legacy-fingerprints.json')['host'], HOME)


def tree(destination, **host_changes):
    """A machine under `destination`: the source's config directory, its own home beside it, and the
    host that reads them out. Returns the config directory to render against, its home, and the host.

    An existing tree is replaced, because re-copying over the same directory is how a test writes one
    refusal into a body, reaches it, and then starts again from what the machine actually says -- the
    same reset every one of these sites used to do with a `copytree` of its own.
    """
    destination = Path(destination)
    for directory in (destination / 'config', destination / 'profiles'):
        shutil.rmtree(directory, ignore_errors=True)
    shutil.copytree(CONFIG, destination / 'config')
    shutil.copytree(HOME, destination / 'profiles')
    return (destination / 'config', destination / 'profiles', stating(HOST, destination / 'profiles',
        **host_changes))


def home(destination):
    """This machine's own home, copied to `destination`, record and all.

    For a test that acts *on* a machine -- taking a configuration out of service -- where the bodies are
    the thing being edited and the source's config directory is only where an engine is defined.
    """
    destination = Path(destination)
    shutil.copytree(HOME, destination)
    return destination


def record(config_dir=CONFIG, host=HOST):
    """What the fixture machine says about itself: its order, its renames, its retirements, its default."""
    return machine_registry(config_dir, host)


# A model body this machine keeps that exactly one configuration loads: the shape a retirement has to
# refuse over, because the day that configuration is taken out of service the body is left with nobody
# offering it and nobody loading it, and `machine_registry()` is right to refuse to read a directory that
# holds one. Named for what it is -- a trial's definition, kept beside the launch it was measured on.
TRIAL = 'qwen27b-q8-pair-arm-trial'


def load_alone(destination, configuration):
    """Give this machine's home a model body `configuration` loads and no other configuration loads.

    The fixture machine owns no such body: every model here is either a configuration's own name or the
    night resident a dozen of them mount, which is exactly why an orphaned definition is a case a test has
    to write rather than find. It is the night resident copied under a name of its own, publishing a
    service ID of its own, added to `configuration`'s `models` -- and it is a definition and nothing more,
    never launched, because what it exists to test is what a retirement says about a body it would leave
    behind, not what that body would have run.
    """
    destination = Path(destination)
    body = copy.deepcopy(read(HOME / 'everyday.json'))
    body.update({'id': TRIAL, 'container_name': 'qwen38-trial', 'host_port': 18082,
        'display_name': body['display_name'] + ' trial'})
    body['arguments']['--alias'] = body['arguments']['--alias'] + '-trial'
    body['catalog']['aliases'] = ['trial']
    atomic_json(destination / (TRIAL + '.json'), body)
    loaded = read(destination / (configuration + '.json'))
    loaded['models'] = [*(loaded.get('models') or []), TRIAL]
    atomic_json(destination / (configuration + '.json'), loaded)
    return TRIAL


def deployment(destination, host_id='rosalina', **host_changes):
    """A machine the shape a real deployment has: one machine, its own home, and nothing else in it.

    The fixture home above is deliberately shared by two machines, because what separates one machine
    from another is a body's own `hosts` line and not a directory per box. A deployment is not like
    that: its `profiles_dir` holds the configurations of the one machine that runs it, and every
    configuration in it renders on that machine's cards.

    That difference is not cosmetic. An act that lands a configuration renders the whole registry out
    of the home it is landing into -- which is what makes a body that only works beside the others it
    was measured against say so before anything is drained -- and a configuration of another machine
    cannot be rendered here at all. So a home holding one makes every such act refuse, for a reason
    that has nothing to do with the configuration being landed. This builds the deployment's shape: a
    copy of the home trimmed to the configurations `host_id` offers, and the host that reads them.

    Returns the config directory, the trimmed home, and the host -- the same contract as `tree`, so a
    test can use either and re-point a controller at the result.
    """
    destination = Path(destination)
    config, home, host = tree(destination, **host_changes)
    host = {**host, 'host_id': host_id}
    record = read(home / 'registry.json')
    offered = [name for name in record['profiles']
        if host_id in (read(home / (name + '.json')).get('hosts') or [])]
    require(offered, 'No fixture configuration is built for ' + repr(host_id))
    kept = set(offered)
    for name in record['profiles']:
        if name not in kept:
            (home / (name + '.json')).unlink()
    record['profiles'] = offered
    # A rename or a retirement has to point at a configuration that is still here, and a default has
    # to be one this machine offers: both are refused otherwise, and both would name a body just cut.
    for field in ('renamed', 'retired'):
        record[field] = {old: new for old, new in (record.get(field) or {}).items() if new in kept}
    if record.get('default_profile') is not None and record['default_profile'] not in kept:
        del record['default_profile']
    atomic_json(home / 'registry.json', record)
    # A model body that only the cut configurations loaded is now a stray, and the record beside the
    # bodies refuses a directory holding one. The same expression `machine_registry` uses to decide.
    loads = {model for name in offered
        for model in (read(home / (name + '.json')).get('models') or []) if isinstance(model, str)}
    for path in sorted(home.glob('*.json')):
        if path.name != 'registry.json' and path.stem not in kept and path.stem not in loads:
            path.unlink()
    return config, home, host
