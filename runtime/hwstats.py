"""Bounded one-hertz GPU telemetry: the living numbers a monitor reads, and nothing else.

The controller has the Docker socket and no GPU of its own, and a one-shot read container per
histogram bar would cost more container starts than the machine has patience for. So the sampler is
the one container this runtime starts in a different shape: a single long-lived detached container
per machine, named and labelled, recreated only when it is not running or when this controller's
own revision has changed under it. Inside it, `nvidia-smi` is asked once a second and the answers
are kept in a ring of at most SAMPLE_LIMIT samples per card -- five minutes of history, bounded by
construction -- and written atomically to `hwstats/latest.json` every WRITE_EVERY seconds.

The controller's `/api/hwstats` reads that file and says how old it is; the ring is the only
history this machine keeps for the sampler, and one atomic replace is the only write, so neither
the state directory nor the container accumulates anything. Nothing here drains, publishes, or
switches: a sampler that dies leaves the file to age rather than the page to fail, and a machine
without one still serves its models.
"""
from __future__ import annotations

import argparse
import collections
from datetime import datetime, timezone
import json
import os
import subprocess
import time

from .system import atomic_json, now

# The sampler's own container name and labels: fixed, so a machine never accumulates samplers, and
# tagged, so `docker ps --filter` finds it without this module's help, and stamped with the
# revision that started it, so a controller updated under it replaces it rather than serving the
# old sampler's numbers beside the new runtime's.
CONTAINER = 'local-ai-runtime-hwstats'
LABEL = 'ai-runtime.hwstats=1'
REVISION_LABEL = 'ai-runtime.hwstats-revision'
# Five minutes at one sample a second: a histogram, not an archive. The ring is the bound; there is
# no second place the history lives.
SAMPLE_LIMIT = 300
# How often the supervisor may look at the sampler container. An inspect is cheap, but a recreate
# check behind every five-second page poll is a daemon call nobody asked for.
CADENCE_SECONDS = 30
# The fields one sample carries, in the order the ring stores them. The payload states this list
# once, beside the cards, so a reader never has to guess the column order.
FIELDS = ('at', 'utilization', 'memory_utilization', 'temperature', 'memory_used', 'memory_total',
    'draw', 'power_limit', 'clock_sm', 'pstate', 'fan')
QUERY = ('uuid,name,utilization.gpu,utilization.memory,temperature.gpu,memory.used,memory.total,'
    'power.draw,power.limit,clocks.sm,pstate,fan.speed')
# nvidia-smi answers these queries with '[N/A]' or 'Not Supported' where it has no value; the same
# list the card agent uses, so a missing reading is a missing reading and not a crash.
MISSING = ('', 'n/a', 'na', 'not supported', 'not available', '[n/a]')


def number(value):
    """One driver field as a float, or None where the driver has nothing to say."""
    text = str(value).strip()
    if text.lower() in MISSING:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def sampler_argv(state_dir, image, revision):
    """The detached sampler container: privileged and networkless exactly like the card reads."""
    out = state_dir / 'hwstats'
    return ['run', '-d', '--name', CONTAINER, '--pull=never', '--privileged', '--user', '0:0',
        '--gpus', 'all', '--network', 'none', '--label', LABEL,
        '--label', REVISION_LABEL + '=' + revision,
        '--volume', str(out) + ':/state', '--entrypoint', 'python3', image,
        '-m', 'runtime.hwstats', '--loop', '--out', '/state/latest.json',
        '--interval', '1', '--write-every', '2']


def sample(rings):
    """One driver pass: append this second's reading to every card's ring, and drop cards gone.

    A card the driver will not answer about keeps its ring and carries the complaint as its `error`;
    a card that has left the machine leaves its ring with it. The listing itself failing is the one
    answer that empties the payload, because then there is no card to attach a complaint to.
    """
    listing = subprocess.run(['nvidia-smi', '--query-gpu=uuid,name', '--format=csv,noheader,nounits'],
        capture_output=True, text=True, timeout=10)
    if listing.returncode:
        return {'error': 'The driver did not answer the card listing.'}
    here = {}
    for line in listing.stdout.strip().splitlines():
        if not line.strip():
            continue
        uuid, _, name = line.partition(',')
        uuid, name = uuid.strip(), name.strip()
        here[uuid] = name
        rings.setdefault(uuid, collections.deque(maxlen=SAMPLE_LIMIT))
    for uuid in [uuid for uuid in rings if uuid not in here]:
        del rings[uuid]
    stamp = now()
    cards = {}
    for uuid, name in here.items():
        ring = rings[uuid]
        row = {'name': name, 'error': None}
        query = subprocess.run(['nvidia-smi', '-i', uuid, '--query-gpu=' + QUERY,
            '--format=csv,noheader,nounits'], capture_output=True, text=True, timeout=10)
        body = query.stdout.strip()
        if query.returncode or ',' not in body:
            # One silent second does not erase what the ring already holds: the complaint is a
            # statement about this sample, and the history is a statement about the machine.
            row['error'] = 'The card did not answer the telemetry query.'
        else:
            keys = [key.strip() for key in QUERY.split(',')]
            values = [value.strip() for value in body.split(',')[:len(keys)]]
            fields = dict(zip(keys, values))
            ring.append([stamp] + [number(fields.get(key)) for key in keys[2:]])
        row['samples'] = list(ring)
        row['live'] = ring[-1] if ring else None
        cards[uuid] = row
    return {'cards': cards}


def main(argv=None):
    """The sampler itself, inside the GPU container: one query a second, one atomic write every two."""
    parser = argparse.ArgumentParser(prog='runtime.hwstats')
    parser.add_argument('--loop', action='store_true', help='sample forever (the container mode)')
    parser.add_argument('--out', required=True, help='where the payload is written atomically')
    parser.add_argument('--interval', type=float, default=1.0)
    parser.add_argument('--write-every', type=float, default=2.0)
    args = parser.parse_args(argv)
    rings = {}
    written_at = 0.0
    while True:
        try:
            payload = sample(rings)
        except Exception as error:  # noqa: BLE001 - a sampler that dies takes the machine's telemetry, not its models
            payload = {'error': str(error).splitlines()[0][:160]}
        if time.monotonic() - written_at >= args.write_every:
            written_at = time.monotonic()
            try:
                atomic_json(args.out, {'version': 1, 'fields': list(FIELDS), 'updated_at': now(),
                    'interval': args.interval, **payload})
                # The sampler owns this file as root, and the controller reads it as its own uid:
                # atomic_json's private 0600 would make every second rewrite a permission error for
                # the one reader the payload exists for. Telemetry is not a secret.
                os.chmod(args.out, 0o644)
            except Exception:  # noqa: BLE001 - an unwritable out path is reported by its absence
                pass
        if not args.loop:
            return 0
        time.sleep(max(args.interval, 0.05))


if __name__ == '__main__':
    raise SystemExit(main())


class Hwstats:
    """The controller's face over the sampler: keep its container alive, and read what it wrote."""

    def __init__(self, controller):
        self.controller = controller
        self.path = controller.state / 'hwstats' / 'latest.json'
        # None, not zero: a controller that has never looked must look now, whatever the process
        # uptime happens to be.
        self.checked_at = None

    def refresh_if_due(self):
        """Called by the status loop; ensures the sampler at most once a cadence and never waits."""
        if self.checked_at is not None and time.monotonic() - self.checked_at < CADENCE_SECONDS:
            return False
        self.checked_at = time.monotonic()
        try:
            return self.ensure()
        except Exception:  # noqa: BLE001 - a machine without a sampler still serves its models
            return False

    def ensure(self):
        """One sampler per machine: started when absent, replaced when not running or of another revision."""
        system = self.controller.system
        existing = system.inspect(CONTAINER)
        if existing is not None:
            labels = (existing.get('Config') or {}).get('Labels') or {}
            running = (existing.get('State') or {}).get('Running') is True
            if running and labels.get(REVISION_LABEL) == self.controller.revision:
                return False
            system.docker('rm', '-f', CONTAINER, check=False)
        system.docker(*sampler_argv(self.controller.state, self.controller.image,
            self.controller.revision))
        return True

    def read(self):
        """The last written payload and its age in seconds, or None when nothing readable is there."""
        try:
            payload = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(payload, dict) or not isinstance(payload.get('cards'), dict):
            return None
        age = None
        stamp = payload.get('updated_at')
        if isinstance(stamp, str):
            try:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds()
            except ValueError:
                age = None
        return payload, age