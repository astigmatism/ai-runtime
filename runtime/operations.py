"""Durable browser operations around the controller's existing runtime transaction."""
from contextlib import ExitStack
import re
import threading
import uuid

from .config import (configurations_for, machine_registry, model_id, models_of, profile_body,
    resolve_profile, unknown_profile)
from .controller import PENDING_PHASES
from . import recipes
from .system import lock, now

OPERATION_ID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
# One vocabulary for "a runtime transaction has not finished", shared with the controller.
PENDING = PENDING_PHASES
MESSAGES = {
    'checking': 'Checking the configuration, model files, and runtime.',
    'draining': 'Waiting for existing requests to finish. New requests are paused.',
    # One message, because a switch does one thing whatever the two configurations are: it loads the
    # models the selected configuration names and stops the ones it does not. Which models those are
    # is said below it, per switch, rather than being baked into five sentences about roles.
    'loading': ('Loading the models of the selected configuration; anything it does not name stops. New '
        'requests remain paused.'),
    'verifying': 'Checking generation and model discovery before reopening requests.',
    'restoring': 'The switch did not complete. Restoring the previous configuration.',
    'succeeded': 'The selected configuration is ready. Requests are open.',
    'failed': 'The switch failed before replacing a backend. The previous configuration was preserved.',
    'recovered': 'The switch failed. The previous configuration was restored and requests are open.',
    'needs-attention': 'Recovery is incomplete. Switching is disabled; an operator must check the runtime.',
    'drain-timeout': 'Existing work did not finish within five minutes. No active generation was stopped.',
    'interrupted': 'The operation was interrupted before a runtime transaction began. No switch was retried.',
    # The restoration is a different promise from a switch, so it says what it is: nothing is
    # serving, and this is the runtime bringing the previous configuration back by itself.
    'restore-restoring': 'Restoring the last-known-good configuration. Requests stay paused until it is serving.',
    'restore-succeeded': 'The last-known-good configuration is serving and requests are open.',
    'restore-recovered': 'The last-known-good configuration is serving and requests are open.',
    'restore-needs-attention': ('The restoration did not complete. It will try again on its own; the reason is in '
        'the runtime transaction, and the button runs the same restoration again.'),
    'restore-failed': ('The restoration could not begin. Nothing was changed; the reason is in the runtime '
        'transaction, and the button runs the same restoration again.'),
    # Saving an edited configuration is a different promise from choosing one, so its own sentences.
    # The phases a save shares with a switch -- prepare, drain, load, verify -- are the same transaction
    # and keep the switch's words; what is said here is what is different about it: the document being
    # installed was written by hand, and a save that does not come back leaves the machine exactly as
    # it was rather than somewhere new.
    'recipe-checking': 'Checking the edited configuration against this machine\'s cards, files and engine.',
    'recipe-restoring': 'The save did not complete. Restoring the configuration that was serving.',
    'recipe-succeeded': 'The edited configuration is saved and serving. Requests are open.',
    'recipe-failed': 'The save did not complete. The configuration as it was is preserved.',
    'recipe-recovered': 'The save failed. The configuration that was serving is back and requests are open.',
    'recipe-needs-attention': ('The save did not complete and recovery needs attention. The recipe is '
        'back as it was; the reason is in the runtime transaction.'),
    'recipe-interrupted': ('The save was interrupted before a runtime transaction began. The recipe is back '
        'as it was and nothing was drained.'),
}
PUBLIC_FIELDS = ('id', 'kind', 'trigger', 'from_profile', 'target_profile', 'revision', 'status', 'phase',
                 'started_at', 'updated_at', 'finished_at', 'error_code', 'already_active', 'stops_models')


def public_operation(operation):
    if not operation:
        return None
    result = {k: operation[k] for k in PUBLIC_FIELDS if k in operation}
    key = operation.get('error_code') or (operation['phase'] if operation['status'] == 'running' else operation['status'])
    if operation.get('kind') == 'restore':
        # A restoration is a different promise from a switch, so it is described in its own words
        # even when it ends in a phase a switch would also have used.
        named = 'restore-' + (operation['phase'] if operation['status'] == 'running' else operation['status'])
        key = named if named in MESSAGES else key
    if operation.get('kind') == 'recipe':
        # A save is a different act from choosing a configuration, so it is described in its own words
        # too -- and an error code names the save's own outcome rather than a switch's. The phases a
        # save genuinely shares with a switch (prepare, drain, load, verify) are the same transaction
        # and keep the switch's sentences: nothing is gained by restating them per kind, and a reader
        # who sees "Drain" should not have to wonder whether this drain is a different kind of drain.
        for outcome in filter(None, [operation.get('error_code'),
                operation['phase'] if operation['status'] == 'running' else operation['status']]):
            named = 'recipe-' + outcome
            if named in MESSAGES:
                key = named
                break
    message = MESSAGES.get(key, MESSAGES.get(operation['status'], 'Runtime status unavailable.'))
    stopping = operation.get('stops_models') or []
    if key == 'loading' and stopping:
        message += ' Stops: ' + ', '.join(stopping) + '.'
    result['message'] = message
    return result


class OperationError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code = status, code


class Operations:
    def __init__(self, controller, state):
        self.controller, self.state = controller, state
        self.mutex = threading.Lock()
        self.worker = None

    def read(self, operation_id):
        if not isinstance(operation_id, str) or not OPERATION_ID.fullmatch(operation_id):
            return None
        return self.controller.load('operations/' + operation_id + '.json')

    def latest(self):
        pointer = self.controller.load('latest-operation.json', {})
        return self.read(pointer.get('id'))

    def save(self, operation):
        operation['updated_at'] = now()
        self.controller.save('operations/' + operation['id'] + '.json', operation)

    def blockers(self):
        c = self.controller
        if not self.state.get('started') or self.state.get('startup_error'):
            return 'Runtime startup checks have not completed.'
        if c.load('router-maintenance.json', {}).get('reserved'):
            return 'A router deployment reserves the runtime.'
        if c.load('transaction.json', {}).get('phase') in PENDING:
            return 'Runtime maintenance or recovery must finish first.'
        if c.load('update-job.json', {}).get('phase') in ('prepared', 'controller-replacement'):
            return 'A source deployment must finish or be recovered first.'
        if not (self.state.get('status') or {}).get('ready'):
            return 'Both models and router discovery must be ready before switching.'
        if (self.latest() or {}).get('status') == 'running':
            return 'A configuration switch is already in progress.'
        return None

    def availability(self):
        reason = self.blockers()
        if reason:
            return {'available': False, 'reason': reason}
        try:
            # Probe only; do no journal I/O while briefly holding the locks.
            with lock(self.controller.state / 'update.lock'), lock(self.controller.state / 'runtime.lock'):
                pass
            return {'available': True, 'reason': None}
        except RuntimeError:
            return {'available': False, 'reason': 'Another runtime operation or source deployment is in progress.'}

    def start(self, request):
        fields = {'profile', 'request_id', 'expected_revision', 'expected_profile'}
        # The target must be a configuration of *this* host, and the pair is checked asymmetrically
        # on purpose: `profile` is what this machine is about to load, so the host's own registry
        # gates it, while `expected_profile` is a report of what is already running -- refusing it
        # for belonging to another machine would strand a host that was given the wrong host_id with
        # no way to switch itself back.
        config_dir, host = self.controller.config_dir, self.controller.host
        selectable = configurations_for(config_dir, host)
        if (not isinstance(request, dict) or set(request) != fields
                or any(not isinstance(request[k], str) for k in fields)
                or resolve_profile(request['profile'], config_dir, host) not in selectable
                or resolve_profile(request['expected_profile'], config_dir, host)
                not in machine_registry(config_dir, host)['selectable']
                or not OPERATION_ID.fullmatch(request['request_id'])
                or not re.fullmatch(r'[0-9a-f]{40}', request['expected_revision'])):
            raise OperationError(400, 'invalid-request',
                'Provide a configuration this host offers, a request UUID, and the observed '
                'configuration/revision.')
        # A renamed configuration is still the configuration the page showed a moment ago, so the old
        # id resolves rather than refusing. The request is stored as sent, which is what makes
        # replaying it by request id the same request.
        profile, expected = resolve_profile(request['profile'], config_dir, host), resolve_profile(
            request['expected_profile'], config_dir, host)
        with self.mutex:
            existing = self.read(request['request_id'])
            if existing:
                if existing['request'] != request:
                    raise OperationError(409, 'request-id-reused', 'This request ID belongs to a different switch.')
                return existing, False
            guards = ExitStack()
            try:
                try:
                    guards.enter_context(lock(self.controller.state / 'update.lock'))
                    guards.enter_context(lock(self.controller.state / 'runtime.lock'))
                except RuntimeError:
                    raise OperationError(409, 'busy', 'Another runtime operation or source deployment is in progress.') from None
                reason = self.blockers()
                if reason:
                    raise OperationError(409, 'unavailable', reason)
                active = self.controller.load('active.json', {})
                if (active.get('revision') != request['expected_revision']
                        or self.controller.revision != request['expected_revision']
                        or active.get('bundle', {}).get('profile') != expected):
                    raise OperationError(409, 'stale-selection', 'The active profile or revision changed. Refresh before switching.')
                # What the switch stops, recorded before anything is drained: the models running now
                # that the target does not name. A switch runs the models its configuration names and
                # nothing else, so this list is the whole cost of the switch, and it is worth saying
                # by model because "some of what is loaded goes away" is not an estimate.
                named = {model_id(model) for model in models_of(config_dir,
                    profile_body(config_dir, host, profile), host)}
                operation = {'id': request['request_id'], 'request': dict(request),
                    'stops_models': [model for model in
                        (active.get('bundle', {}).get('compose', {}).get('services') or {})
                        if model not in named],
                    'from_profile': expected, 'target_profile': profile,
                    'revision': request['expected_revision'], 'status': 'running', 'phase': 'checking', 'started_at': now()}
                self.save(operation)
                self.controller.save('latest-operation.json', {'id': operation['id']})
                self.worker = threading.Thread(target=self.run, args=(operation, guards), daemon=True)
                try:
                    self.worker.start()
                except Exception:
                    self.complete(operation, 'failed')
                    raise
                return dict(operation), True
            except BaseException:
                guards.close()
                raise

    def restore_blockers(self):
        """Why a restoration may not start right now.

        Deliberately not the switch's list. A runtime that is not serving, is not ready, or has an
        interrupted transaction is precisely when a restoration is needed, so none of those can be
        reasons to refuse one. What is refused is a competing owner of the router or the checkout,
        and a host with no recorded release to bring back.
        """
        c = self.controller
        if c.load('router-maintenance.json', {}).get('reserved'):
            return 'A router deployment reserves the runtime.'
        if c.load('update-job.json', {}).get('phase') in ('prepared', 'controller-replacement'):
            return 'A source deployment must finish or be recovered first.'
        if (self.latest() or {}).get('status') == 'running' or (self.worker and self.worker.is_alive()):
            return 'Another runtime operation is already in progress.'
        if c.last_known_good() is None:
            return 'No last-known-good release is recorded; operator attention required.'
        return None

    def restore_availability(self):
        reason = self.restore_blockers()
        if reason:
            return {'available': False, 'reason': reason}
        try:
            # Probe only; do no journal I/O while briefly holding the locks.
            with lock(self.controller.state / 'update.lock'), lock(self.controller.state / 'runtime.lock'):
                pass
            return {'available': True, 'reason': None}
        except RuntimeError:
            return {'available': False, 'reason': 'Another runtime operation or source deployment is in progress.'}

    def start_restore(self, request):
        """Admit the one-action restore: no profile, and nothing observed beforehand."""
        if (not isinstance(request, dict) or set(request) != {'request_id'}
                or not isinstance(request.get('request_id'), str)
                or not OPERATION_ID.fullmatch(request['request_id'])):
            raise OperationError(400, 'invalid-request', 'Provide only a request UUID.')
        with self.mutex:
            existing = self.read(request['request_id'])
            if existing:
                if existing.get('kind') != 'restore' or existing.get('request') != dict(request):
                    raise OperationError(409, 'request-id-reused', 'This request ID belongs to a different operation.')
                return existing, False
            guards = ExitStack()
            try:
                try:
                    guards.enter_context(lock(self.controller.state / 'update.lock'))
                    guards.enter_context(lock(self.controller.state / 'runtime.lock'))
                except RuntimeError:
                    raise OperationError(409, 'busy', 'Another runtime operation or source deployment is in progress.') from None
                reason = self.restore_blockers()
                if reason:
                    raise OperationError(409, 'unavailable', reason)
                return self.begin_restore(guards, 'portal', operation_id=request['request_id']), True
            except BaseException:
                guards.close()
                raise

    def begin_restore(self, guards, trigger, operation_id=None):
        """Start the restoration in its own worker so the page keeps polling while it runs."""
        good = self.controller.last_known_good() or {}
        profile = good.get('bundle', {}).get('profile')
        operation = {'id': operation_id or str(uuid.uuid4()), 'kind': 'restore', 'trigger': trigger,
            'from_profile': self.controller.load('transaction.json', {}).get('profile') or profile,
            'target_profile': profile, 'revision': self.controller.revision,
            'status': 'running', 'phase': 'restoring', 'started_at': now()}
        if operation_id:
            operation['request'] = {'request_id': operation_id}
        self.save(operation)
        self.controller.save('latest-operation.json', {'id': operation['id']})
        self.worker = threading.Thread(target=self.run_restore, args=(operation, guards), daemon=True)
        try:
            self.worker.start()
        except Exception:
            self.complete(operation, 'needs-attention', 'The restoration could not be started.')
            raise
        return dict(operation)

    def restore_if_due(self):
        """Run a scheduled restoration when its timer has come due. This is the retry on a timer.

        A failed attempt schedules the next one, so as long as this loop is alive the runtime
        keeps trying until it is serving; nothing here waits for a person to notice.
        """
        with self.mutex:
            if self.worker and self.worker.is_alive():
                return None
        if not self.controller.restoration_due():
            return None
        guards = ExitStack()
        try:
            try:
                guards.enter_context(lock(self.controller.state / 'update.lock'))
                guards.enter_context(lock(self.controller.state / 'runtime.lock'))
            except RuntimeError:
                return None  # Something else owns the runtime this tick; the schedule still stands.
            if not self.controller.restoration_due():
                return None
            return self.begin_restore(guards, 'supervisor')
        except BaseException:
            guards.close()
            raise

    def run_restore(self, operation, guards):
        c = self.controller
        def progress(phase):
            operation['phase'] = phase
            self.save(operation)
        try:
            c._restore_locked(operation_id=operation['id'], progress=progress)
            self.publish_status(c.status())
            self.complete(operation, 'recovered')
        except BaseException as error:
            # This receipt is what a person reads when the box is not serving, so the reason stays
            # with it. The next attempt is already scheduled by the failed pass.
            tx = c.load('transaction.json', {})
            status = 'needs-attention'
            if tx.get('id') == operation['id'] and tx.get('phase') in ('succeeded', 'failed', 'recovered'):
                status = tx['phase']
            self.publish_status(c.status())
            self.complete(operation, status, str(error))
        finally:
            guards.close()

    def publish_status(self, snapshot):
        # A slow poll started before the switch must not overwrite newer health.
        with self.mutex:
            if snapshot.get('updated_at', '') >= (self.state.get('status') or {}).get('updated_at', ''):
                self.state['status'] = snapshot

    # -------------------------------------------------------------------------------- a hand edit
    # Saving an edited configuration is a third kind of act beside choosing one and restoring one.
    # It writes a document this machine keeps, and then -- when the document describes the
    # configuration that is serving -- it runs the same transaction a switch runs. So it needs its
    # own admission rules, its own words, and its own way back.

    def recipe_blockers(self):
        """Why a hand edit may not be installed right now.

        Deliberately not the switch's list. A machine that is not serving, is not ready, or has not
        finished its startup checks is precisely when its configuration has to be fixable, so none of
        those can be a reason to refuse a save. What is refused is a competing owner of the machine:
        a router deployment, a source deployment, another operation, or an interrupted runtime
        transaction the controller's own recovery has not finished -- the last because
        `_transition_locked` refuses it, and saying so at the door is cheaper than staging an
        exchange and tearing it down again.
        """
        c = self.controller
        if c.load('router-maintenance.json', {}).get('reserved'):
            return 'A router deployment reserves the runtime.'
        if c.load('update-job.json', {}).get('phase') in ('prepared', 'controller-replacement'):
            return 'A source deployment must finish or be recovered first.'
        if c.load('transaction.json', {}).get('phase') in PENDING:
            return 'Runtime maintenance or recovery must finish first.'
        if (self.latest() or {}).get('status') == 'running' or (self.worker and self.worker.is_alive()):
            return 'Another runtime operation is already in progress.'
        return None

    def recipe_availability(self):
        reason = self.recipe_blockers()
        if reason:
            return {'available': False, 'reason': reason}
        try:
            # Probe only; do no journal I/O while briefly holding the locks.
            with lock(self.controller.state / 'update.lock'), lock(self.controller.state / 'runtime.lock'):
                pass
            return {'available': True, 'reason': None}
        except RuntimeError:
            return {'available': False, 'reason': 'Another runtime operation or source deployment is in progress.'}

    def start_recipe(self, request):
        """Admit a save of one hand-edited configuration body.

        The body is checked here rather than left to the transaction, because the checks that cost
        nothing but a keystroke -- is it JSON, does it still call itself what its file is named --
        deserve a refusal at the door instead of a receipt that says the save failed. Everything
        that needs the asset library, the cards or the engine is left to the install, which checks
        it under both locks against the whole registry.

        The expected pair is checked the same asymmetric way a switch checks it: the configuration
        being edited must be one this host offers, while `expected_profile` is only a report of what
        is already running, so a host that was given the wrong host_id can still fix itself.
        """
        fields = {'profile', 'recipe', 'request_id', 'expected_revision', 'expected_profile'}
        config_dir, host = self.controller.config_dir, self.controller.host
        if (not isinstance(request, dict) or set(request) != fields
                or any(not isinstance(request[k], str) for k in fields)
                or not OPERATION_ID.fullmatch(request['request_id'])
                or not re.fullmatch(r'[0-9a-f]{40}', request['expected_revision'])):
            raise OperationError(400, 'invalid-request',
                'Provide the configuration to edit, the body to save, a request UUID, and the '
                'observed configuration and revision.')
        profile = resolve_profile(request['profile'], config_dir, host)
        expected = resolve_profile(request['expected_profile'], config_dir, host)
        if profile not in configurations_for(config_dir, host):
            raise OperationError(400, 'unknown-configuration',
                unknown_profile(request['profile'], config_dir, host))
        if expected not in machine_registry(config_dir, host)['selectable']:
            raise OperationError(400, 'unknown-configuration',
                unknown_profile(request['expected_profile'], config_dir, host))
        with self.mutex:
            existing = self.read(request['request_id'])
            if existing:
                if existing.get('kind') != 'recipe' or existing.get('request') != dict(request):
                    raise OperationError(409, 'request-id-reused', 'This request ID belongs to a different save.')
                return existing, False
            # Only a request that has never been seen is judged by its body. A replayed id is
            # answered by the receipt it already earned, even if the body that arrived beside it the
            # second time would not have been accepted: "this request ID belongs to a different save"
            # is the more specific and more actionable answer, and it is the one that tells the
            # caller its retry is the bug rather than its document.
            refusal = recipes.check_edit(profile, request['recipe'])
            if refusal:
                raise OperationError(400, 'invalid-recipe', refusal)
            guards = ExitStack()
            try:
                try:
                    guards.enter_context(lock(self.controller.state / 'update.lock'))
                    guards.enter_context(lock(self.controller.state / 'runtime.lock'))
                except RuntimeError:
                    raise OperationError(409, 'busy',
                        'Another runtime operation or source deployment is in progress.') from None
                reason = self.recipe_blockers()
                if reason:
                    raise OperationError(409, 'unavailable', reason)
                active = self.controller.load('active.json', {})
                if (active.get('revision') != request['expected_revision']
                        or self.controller.revision != request['expected_revision']
                        or active.get('bundle', {}).get('profile') != expected):
                    raise OperationError(409, 'stale-selection',
                        'The active configuration or revision changed. Refresh before saving.')
                operation = {'id': request['request_id'], 'request': dict(request), 'kind': 'recipe',
                    'from_profile': expected, 'target_profile': profile,
                    'revision': request['expected_revision'], 'status': 'running', 'phase': 'checking',
                    'started_at': now()}
                self.save(operation)
                self.controller.save('latest-operation.json', {'id': operation['id']})
                self.worker = threading.Thread(target=self.run_recipe, args=(operation, guards), daemon=True)
                try:
                    self.worker.start()
                except Exception:
                    self.complete(operation, 'failed', 'The save could not be started.')
                    raise
                return dict(operation), True
            except BaseException:
                guards.close()
                raise

    def run_recipe(self, operation, guards):
        c = self.controller
        def record(fields):
            # The way back, persisted before anything is exchanged: if this process stops between
            # the swap and the end of the transaction, no later pass remembers the body as it was.
            operation.update(fields)
            self.save(operation)
        def progress(phase):
            operation['phase'] = phase
            self.save(operation)
        try:
            recipes.edit(c, operation['target_profile'], operation['request']['recipe'],
                record=record, progress=progress, operation_id=operation['id'])
            self.publish_status(c.status())
            self.complete(operation, 'succeeded')
        except BaseException as error:
            tx = c.load('transaction.json', {})
            status = 'failed'
            if tx.get('id') == operation['id']:
                status = tx['phase'] if tx['phase'] in ('succeeded', 'failed', 'recovered') else 'needs-attention'
            code = 'drain-timeout' if status == 'failed' and 'Drain timed out' in str(error) else None
            self.publish_status(c.status())
            self.complete(operation, status, str(error), code)
        finally:
            guards.close()

    def revert_recipe(self, operation):
        """Put a configuration body back after a save that did not finish.

        A save that failed inside the controller has already been undone: `install_locked` reverses
        its own exchange, so the machine is left holding the body it had. This is for the case that
        reversal cannot cover -- the process stopped between swapping the directories and finishing
        the transaction. The machine then holds a body nobody verified while the release on record
        is the one that served, and the next boot would render the unverified body and find out the
        hard way.

        Writing the pre-edit text back is idempotent and asks nothing of the candidate directory,
        which may or may not still be there depending on where the process stopped. The candidate is
        discarded either way: it is a copy, and the home is the record.
        """
        if operation.get('reverted') or operation.get('before') is None:
            return
        try:
            recipes.restore_body(self.controller, operation['target_profile'], operation['before'])
            if operation.get('candidate'):
                recipes.discard(operation['candidate'])
        except Exception:
            # A home that cannot be read is not a reason to mark the receipt as put back when it
            # was not. The next pass tries again, and a receipt that lies about the way back is
            # worse than one that has not taken it yet.
            return
        operation['reverted'] = True
        self.save(operation)

    def complete(self, operation, status, error=None, error_code=None, finished_at=None):
        operation.update(status=status, phase='finished', finished_at=finished_at or now(), error=error, error_code=error_code)
        self.save(operation)

    def run(self, operation, guards):
        c = self.controller
        def progress(phase):
            operation['phase'] = phase
            self.save(operation)
        try:
            # Cheap admission used the cached health; recheck live health under both locks
            # before hashing or changing anything. The HTTP request never waits for this.
            if not c.status()['ready']:
                raise RuntimeError('Runtime is no longer ready')
            result = c._transition_locked(operation['target_profile'], operation_id=operation['id'],
                progress=progress)
            operation['already_active'] = result.get('already_active', False)
            self.publish_status(c.status())
            self.complete(operation, 'succeeded')
        except BaseException as error:
            tx = c.load('transaction.json', {})
            status = 'failed'
            if tx.get('id') == operation['id']:
                status = tx['phase'] if tx['phase'] in ('succeeded', 'failed', 'recovered') else 'needs-attention'
            code = 'drain-timeout' if status == 'failed' and 'Drain timed out' in str(error) else None
            self.publish_status(c.status())
            self.complete(operation, status, str(error), code)
        finally:
            guards.close()

    def reconcile_interrupted(self):
        """Resolve receipts, never resume/retry a transition or alter a transaction."""
        try:
            # Receipt reconciliation never changes backends. Taking update.lock here
            # would prevent a replacement controller from reconciling receipts
            # while the Portal updater waits for its health.
            with lock(self.controller.state / 'runtime.lock'):
                # Scan receipts as well as the pointer: a process can stop between
                # persisting a request and updating latest-operation.json.
                records = [self.read(path.stem) for path in (self.controller.state / 'operations').glob('*.json')]
                records = [record for record in records if record]
                if not records:
                    return
                latest = max(records, key=lambda record: record['started_at'])
                if (self.latest() or {}).get('id') != latest['id']:
                    self.controller.save('latest-operation.json', {'id': latest['id']})
                tx = self.controller.load('transaction.json', {})
                for op in records:
                    if op['status'] not in ('running', 'needs-attention'):
                        continue
                    if tx.get('id') == op['id']:
                        phase = tx.get('phase')
                        status = phase if phase in ('succeeded', 'failed', 'recovered') else 'needs-attention'
                        if op['status'] != status:
                            self.complete(op, status, finished_at=tx.get('finished_at'))
                    elif op['status'] == 'running':
                        if op['phase'] == 'checking':
                            self.complete(op, 'failed', error_code='interrupted')
                        else:
                            self.complete(op, 'needs-attention')
                    # A save that did not land has left a body nobody verified in the machine's
                    # home. Putting it back is not resuming a transition and does not alter the
                    # transaction: it restores a document, which is what the exchange inside
                    # `install_locked` would have done had this process lived to run it. A save
                    # whose transaction succeeded keeps the body it installed -- that is the one
                    # outcome where the edit is meant to still be there.
                    if op.get('kind') == 'recipe' and op['status'] != 'succeeded':
                        self.revert_recipe(op)
        except RuntimeError:
            pass  # A live worker, CLI, or Portal updater owns these locks.
