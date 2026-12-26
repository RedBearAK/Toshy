#!/usr/bin/env python3
"""
tests/start_notice_scenes.py

A driver for the start notice's decision function (decide() in
'scripts/toshy-start-notice.py') that plays the service's loop without any I/O: a scene is a
script of timed facts (the config service's state, pokes, the keymapper becoming ready, the
window's reports), and the driver steps a pretend monotonic clock in quarter seconds, takes
a look whenever look_interval() says one is due, answers 'look' and 'read_preference' as the
service does, and records every action with its time.

The driver also holds what must be true of every scene: one window at a time (a window is
opened only when none is there), a status text of the published form, and no action other
than the documented ones.
"""
__version__ = '20261222'

import os
import re
import sys
import importlib.util

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

NOTICE_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-start-notice.py')
STEP_SECS = 0.25
STATUS_RGX = re.compile(r'^(idle|(splash|following|quiet|checking) pid=[0-9]+)$')
ACTION_KINDS = ('look', 'read_preference', 'open_window', 'say', 'notify', 'withdraw', 'status',
                'log', 'new_judge')


def load_notice():
    spec = importlib.util.spec_from_file_location('toshy_start_notice', NOTICE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


notice = load_notice()


def unit(state='active', pid=0, restarts=0, substate=None, result='success', status='0'):
    """A Look at the config service."""
    substate = substate or {'active': 'running', 'activating': 'start-pre',
                            'inactive': 'dead', 'failed': 'failed'}.get(state, 'dead')
    return notice.Look(state=state, substate=substate, pid=pid, restarts=restarts,
                       result=result, status=status)


def waiting(restarts):
    """The config service between two automatic restarts."""
    return unit('activating', 0, restarts, substate='auto-restart', result='exit-code',
                status='1')


class Scene:
    """Facts by time: ('unit', Look) from then on; ('poke',); ('ready', pid) from then on the
    keymapper of pid is ready; ('window', what, value); ('preference', bool) from then on;
    ('startup',) the service's own start (a scene without it starts idle at time 0)."""

    def __init__(self, facts, preference=True, startup_look=None):
        self.facts = sorted(facts, key=lambda fact: fact[0])
        self.preference = preference
        self.state = notice.State()
        self.look = startup_look
        self.ready_pids = set()
        self.now = 0.0
        self.last_look_at = 0.0
        self.records = []               # (time, action)
        self.looks = []                 # times of every look taken
        self.window_open = False
        self.pending_judge = False
        self.started = startup_look is not None

    def feed(self, event):
        queue = [event]
        while queue:
            current = queue.pop(0)
            # A window that has just ended is gone: the event may open the next one.
            ended = current[0] == 'window' and current[1] in ('exited', 'refused')
            before_window = None if ended else self.state.window
            self.state, actions = notice.decide(self.state, current)
            for action in actions:
                assert action[0] in ACTION_KINDS, action
                self.records.append((self.now, action))
                if action[0] == 'look':
                    self.looks.append(self.now)
                    self.last_look_at = self.now
                    queue.append(('look', self.look, self.now, 'poke'))
                    self.pending_judge = True
                elif action[0] == 'read_preference':
                    queue.append(('preference', self.preference, self.now))
                elif action[0] == 'open_window':
                    assert before_window is None and not self.window_open, \
                        f'a second window at {self.now}'
                    self.window_open = True
                elif action[0] == 'status':
                    assert STATUS_RGX.match(action[1]), action
        if self.pending_judge:
            self.pending_judge = False
            self.judge()

    def judge(self):
        """The service's judge: ready when the look's main process is ready."""
        look = self.look
        if (self.state.mode in ('sequence', 'reported', 'checking') and look is not None
                and look.state == 'active' and look.pid in self.ready_pids):
            self.feed(('ready', look.pid, self.now))

    def apply(self, fact):
        kind = fact[1]
        if kind == 'unit':
            self.look = fact[2]
        elif kind == 'poke':
            self.feed(('poke', self.now))
        elif kind == 'ready':
            self.ready_pids.add(fact[2])
        elif kind == 'window':
            if fact[2] in ('exited', 'refused'):
                self.window_open = False
            self.feed(('window', fact[2], fact[3] if len(fact) > 3 else None, self.now))
        elif kind == 'preference':
            self.preference = fact[2]

    def run(self, until):
        if self.started:
            self.feed(('startup', self.look, 0.0))
            self.judge()
        pending = list(self.facts)
        steps = int(round(until / STEP_SECS))
        for step in range(steps + 1):
            self.now = step * STEP_SECS
            while pending and pending[0][0] <= self.now + 1e-9:
                self.apply(pending.pop(0))
            interval = notice.look_interval(self.state)
            if interval is not None and self.now >= self.last_look_at + interval - 1e-9:
                self.looks.append(self.now)
                self.last_look_at = self.now
                self.feed(('look', self.look, self.now, 'poll'))
                self.judge()
            self.feed(('tick', self.now))
        return self

    # -- what happened --

    def shown(self):
        """The texts given to the window or a notification, in order: ('open', word),
        ('say', word), ('notify', word), and ('withdraw', 'starting') for a 'starting'
        notification withdrawn."""
        names = {'open_window': 'open', 'say': 'say', 'notify': 'notify'}
        return [(names[action[0]], action[1]) if action[0] in names
                else ('withdraw', 'starting') for _, action in self.records
                if action[0] in names or action[0] == 'withdraw']

    def words(self):
        return [word for _, word in self.shown()]

    def shown_at(self):
        names = {'open_window': 'open', 'say': 'say', 'notify': 'notify'}
        return [(when, names[action[0]], action[1]) for when, action in self.records
                if action[0] in names]

    def statuses(self):
        return [action[1] for _, action in self.records if action[0] == 'status']

    def log(self):
        return '\n'.join(action[1] for _, action in self.records if action[0] == 'log')

    def count(self, kind):
        return sum(1 for _, action in self.records if action[0] == kind)

# End of File #
