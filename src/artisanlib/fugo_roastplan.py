#
# ABOUT
# FUGO CAFFE modification of Artisan (Coffed 5kg):
#   the day's roast schedule, the parameters kept per bean and the end-of-roast rule (no GUI code in here)
#
# LICENSE
# This program or module is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.

import copy
import datetime
import json
import logging
import os
import uuid
from typing import Any, Final

from artisanlib.util import deserialize, serialize
from artisanlib.fugo_beans import group_key, parse_name, split_version

_log: Final[logging.Logger] = logging.getLogger(__name__)

PLAN_FILENAME: Final[str] = 'fugo_roast_plan.json'

# parameters of a bean; None: not set
DEFAULTS: Final[dict[str, Any]] = {
    'start': {},            # event type name -> value sent when the roast is prepared (火力, 風量, 滾筒)
    'fc_temp': None,        # bean temperature at which first crack is marked
    'fc_time': None,        # roast time (s) of the last first crack, for information
    'fc_auto': True,        # mark first crack when fc_temp is reached
    'end_temp': None,       # target bean temperature at the end of the roast
    'dev_time': None,       # target time (s) from first crack to the end
    'tolerance': 1.0,       # temperature reached first: degrees the roast may run over while waiting for the time
    'compensation': 15,     # time reached first: seconds at most to wait for the temperature
}

# states of the end-of-roast rule
IDLE: Final[str] = 'idle'               # nothing to decide yet (no first crack, no targets)
RUNNING: Final[str] = 'running'         # neither target reached
WAIT_TIME: Final[str] = 'wait_time'     # temperature reached, waiting for the time
WAIT_TEMP: Final[str] = 'wait_temp'     # time reached, waiting for the temperature
FINISH: Final[str] = 'finish'


FILE_FIELD: Final[str] = 'fugo_params'   # the entry of a profile file holding the parameters of its curve

def bean_key(path:str) -> str:
    """Identifies a curve file in the store: its file name. The parameters themselves travel inside the file."""
    return os.path.splitext(os.path.basename(path))[0].lower()

def legacy_key(path:str) -> str:
    """The key of earlier versions, shared by all versions of one curve: where a file without parameters looks first."""
    return group_key(os.path.splitext(os.path.basename(path))[0])[0]

def read_file_params(path:str) -> dict[str, Any]|None:
    """The parameters kept inside a curve file, None if it holds none."""
    try:
        if os.path.isfile(path):
            stored = deserialize(path).get(FILE_FIELD)
            if isinstance(stored, dict):
                return {k: v for k, v in stored.items() if k in DEFAULTS}
    except Exception as e: # pylint: disable=broad-except
        _log.exception(e)
    return None

def write_file_params(path:str, params:dict[str, Any]) -> bool:
    """Writes the parameters into the curve file. Only this one entry of the file changes: everything else is
    written back as read. Written to a file next to it first and swapped in, so a crash cannot leave a broken
    file behind; the date of the file is kept."""
    try:
        if not os.path.isfile(path):
            return False
        profile = deserialize(path)
        if not profile:   # not readable as a profile: left alone
            return False
        if profile.get(FILE_FIELD) == params:
            return True
        profile[FILE_FIELD] = copy.deepcopy(params)
        stat = os.stat(path)
        tmp = path + '.fugo-tmp'
        serialize(tmp, profile)
        if deserialize(tmp) != profile:   # must read back as written
            os.remove(tmp)
            return False
        os.replace(tmp, path)
        os.utime(path, (stat.st_atime, stat.st_mtime))
        return True
    except Exception as e: # pylint: disable=broad-except
        _log.exception(e)
        return False

def bean_title(path:str) -> str:
    stem = os.path.splitext(os.path.basename(path))[0]
    parsed = parse_name(stem)
    return str(parsed['bean']) if parsed is not None else split_version(stem)[0]

def bean_subtitle(path:str) -> str:
    stem = os.path.splitext(os.path.basename(path))[0]
    parsed = parse_name(stem)
    if parsed is None:
        version = split_version(stem)[1]
        return f'{version} 版' if version else ''
    version = str(parsed['version'])
    return '・'.join([str(parsed['country']), f"{float(str(parsed['kg'])):g}kg", f'{version} 版' if version else '原版'])

def end_decision(bt:float|None, dev:float|None, params:dict[str, Any]) -> tuple[str, float|None]:
    """The end-of-roast rule. bt: bean temperature, dev: seconds since first crack (None before it).
    Returns the state and, while waiting, the seconds left at most (None if open).

    Both targets reached -> finish.
    Temperature first    -> wait for the time, but finish at once if the roast runs over by more than the tolerance.
    Time first           -> wait for the temperature, at most for the compensation time."""
    end_temp = params.get('end_temp')
    dev_time = params.get('dev_time')
    if bt is None or (end_temp is None and dev_time is None):
        return IDLE, None
    if dev_time is None:
        return (FINISH, None) if bt >= end_temp else (RUNNING, None)
    if dev is None:
        return IDLE, None
    time_reached = dev >= dev_time
    if end_temp is None:
        return (FINISH, None) if time_reached else (RUNNING, dev_time - dev)
    temp_reached = bt >= end_temp
    if temp_reached and time_reached:
        return FINISH, None
    if temp_reached:
        if bt > end_temp + float(params.get('tolerance', 1.0)):
            return FINISH, None
        return WAIT_TIME, dev_time - dev
    if time_reached:
        left = dev_time + float(params.get('compensation', 15)) - dev
        return (FINISH, None) if left <= 0 else (WAIT_TEMP, left)
    return RUNNING, dev_time - dev


class RoastPlan:
    """The queue of roasts to do, the roast in progress and the parameters per bean, kept in a JSON file."""

    def __init__(self, path:str) -> None:
        self.path = path
        self.data:dict[str, Any] = {'version': 1, 'beans': {}, 'queue': [], 'current': None, 'done': {}}
        self.files:dict[str, str] = {}   # key -> the curve file its parameters are written into
        self.load()

    def load(self) -> None:
        try:
            if os.path.isfile(self.path):
                with open(self.path, encoding='utf-8') as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    self.data.update(loaded)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    def save(self) -> None:
        try:
            tmp = self.path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(self.data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    # -- parameters per bean -----------------------------------------------------------------------

    def params(self, key:str) -> dict[str, Any]:
        result = copy.deepcopy(DEFAULTS)
        stored = self.data['beans'].get(key, {})
        result.update({k: v for k, v in stored.items() if k in DEFAULTS})
        return result

    def _beans_on_disk(self) -> None:
        """Takes over the beans another running Artisan stored meanwhile, so that saving here does not lose them."""
        try:
            if os.path.isfile(self.path):
                with open(self.path, encoding='utf-8') as f:
                    beans = json.load(f).get('beans', {})
                for key, stored in beans.items():
                    self.data['beans'].setdefault(key, stored)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    def set_param(self, key:str, name:str, value:Any) -> None:
        if key and name in DEFAULTS:
            self._beans_on_disk()
            self.data['beans'].setdefault(key, {})[name] = value
            self.save()
            self._to_file(key)

    def _to_file(self, key:str) -> None:
        if key in self.files and self.has_params(key):
            write_file_params(self.files[key], self.data['beans'][key])

    def attach(self, path:str) -> None:
        """Ties a curve file to its parameters. Those inside the file count; a file without takes what the store
        holds for it (also under the key of earlier versions) and gets it written into it."""
        key = bean_key(path)
        self.files[key] = path
        inside = read_file_params(path)
        if inside is not None:
            if self.data['beans'].get(key) != inside:
                self.data['beans'][key] = inside
                self.save()
            return
        self.inherit(key, legacy_key(path))
        self._to_file(key)

    def has_params(self, key:str) -> bool:
        return bool(self.data['beans'].get(key))

    def inherit(self, key:str, source:str) -> bool:
        """A curve saved under another name starts with the parameters of the curve it was made from."""
        if key and source and key != source and not self.has_params(key) and self.has_params(source):
            self._beans_on_disk()
            self.data['beans'][key] = copy.deepcopy(self.data['beans'][source])
            self.save()
            self._to_file(key)
            return True
        return False

    def set_start(self, key:str, event_name:str, value:int|None) -> None:
        if not key:
            return
        start = dict(self.params(key)['start'])
        if value is None:
            start.pop(event_name, None)
        else:
            start[event_name] = int(value)
        self.set_param(key, 'start', start)

    # -- schedule -------------------------------------------------------------------------------------

    def queue(self) -> list[dict[str, Any]]:
        return list(self.data['queue'])

    def current(self) -> dict[str, Any]|None:
        return self.data.get('current')

    def add(self, path:str, position:int|None = None) -> dict[str, Any]:
        item = {'id': uuid.uuid4().hex[:8], 'path': path}
        if position is None:
            self.data['queue'].append(item)
        else:
            self.data['queue'].insert(max(0, position), item)
        self.save()
        return item

    def _find(self, item_id:str) -> int:
        return next((i for i, item in enumerate(self.data['queue']) if item['id'] == item_id), -1)

    def duplicate(self, item_id:str|None = None) -> dict[str, Any]|None:
        """One more roast of the same curve: right after the given item, else after the roast in progress."""
        i = self._find(item_id) if item_id else -1
        if i >= 0:
            return self.add(self.data['queue'][i]['path'], i + 1)
        source = self.current() or (self.data['queue'][-1] if self.data['queue'] else None)
        return self.add(source['path'], 0 if source is self.current() else None) if source else None

    def move(self, item_id:str, delta:int) -> None:
        i = self._find(item_id)
        j = i + delta
        if i >= 0 and 0 <= j < len(self.data['queue']):
            queue = self.data['queue']
            queue[i], queue[j] = queue[j], queue[i]
            self.save()

    def groups(self) -> list[dict[str, Any]]:
        """The queue with roasts of the same curve that follow each other taken together: [{'path', 'ids'}]."""
        result:list[dict[str, Any]] = []
        for item in self.data['queue']:
            if result and result[-1]['path'] == item['path']:
                result[-1]['ids'].append(item['id'])
            else:
                result.append({'path': item['path'], 'ids': [item['id']]})
        return result

    def move_group(self, item_id:str, delta:int) -> None:
        """Moves all roasts of the group holding item_id before the previous (-1) / behind the next (+1) group."""
        groups = self.groups()
        i = next((k for k, g in enumerate(groups) if item_id in g['ids']), -1)
        j = i + (1 if delta > 0 else -1)
        if i >= 0 and 0 <= j < len(groups):
            groups[i], groups[j] = groups[j], groups[i]
            by_id = {item['id']: item for item in self.data['queue']}
            self.data['queue'] = [by_id[x] for g in groups for x in g['ids']]
            self.save()

    def move_group_to(self, item_id:str, position:int|None) -> None:
        """Moves the roasts of the group holding item_id before the roast now at `position` of the queue (None: to the end)."""
        group = next((g for g in self.groups() if item_id in g['ids']), None)
        if group is None:
            return
        queue = self.data['queue']
        moved = [item for item in queue if item['id'] in group['ids']]
        rest = [item for item in queue if item['id'] not in group['ids']]
        at = len(rest) if position is None else sum(1 for item in queue[:max(0, position)] if item['id'] not in group['ids'])
        self.data['queue'] = rest[:at] + moved + rest[at:]
        self.save()

    def remove_group(self, item_id:str) -> None:
        group = next((g for g in self.groups() if item_id in g['ids']), None)
        if group is not None:
            self.data['queue'] = [item for item in self.data['queue'] if item['id'] not in group['ids']]
            self.save()

    def remove(self, item_id:str) -> None:
        i = self._find(item_id)
        if i >= 0:
            del self.data['queue'][i]
            self.save()

    def start_next(self) -> dict[str, Any]|None:
        """The first roast of the queue becomes the one in progress."""
        if not self.data['queue']:
            return None
        self.data['current'] = self.data['queue'].pop(0)
        self.save()
        return self.data['current']

    def finish_current(self, today:str|None = None) -> None:
        """The roast in progress is done (dropped)."""
        if self.data.get('current') is not None:
            self.data['current'] = None
            day = today or datetime.date.today().isoformat()
            self.data['done'] = {day: int(self.data.get('done', {}).get(day, 0)) + 1} # only today's count is kept
            self.save()

    def done_today(self, today:str|None = None) -> int:
        return int(self.data.get('done', {}).get(today or datetime.date.today().isoformat(), 0))
