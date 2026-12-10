"""Bounded, metadata-only observations of UDP assembly and WebSocket sending."""
import asyncio
from collections import deque
from contextlib import asynccontextmanager
import json
from pathlib import Path
import time
import uuid


def distribution(values):
    values = sorted(values)
    if not values:
        return None
    return {'n': len(values), 'min': values[0], 'p50': values[(len(values)-1)//2],
            'p95': values[int((len(values)-1)*.95)], 'max': values[-1]}


class VideoTimingRecorder:
    def __init__(self, output=None):
        self.output = Path(output) if output is not None else (
            Path(__file__).resolve().parents[1] / '.runtime/video-server-timing.jsonl')
        self.run_id = uuid.uuid4().hex
        self.rows = deque(maxlen=600)
        self.recent_keys = set()
        self.active = {}
        self.events = deque(maxlen=1800)
        self.dropped_events = 0
        self.trace_misses = 0
        self.connection_count = 0
        self.log_error = None
        self.stop = asyncio.Event()

    @asynccontextmanager
    async def lifespan(self, _app):
        task = asyncio.create_task(self._writer())
        try:
            yield
        finally:
            self.stop.set()
            await task

    def connection(self, view):
        self.connection_count += 1
        return VideoConnectionTiming(self, view, self.connection_count)

    def snapshot_row(self, row):
        value = {k: v for k, v in row.items() if not k.startswith('_')}
        if row['s3'] is None and row['status'] in ('assembled', 'config-send', 'ready', 'sending'):
            begin = row['_s2mono'] if row['s2'] is not None else row['_s1mono']
            value['pendingForMs'] = (time.perf_counter_ns() - begin) / 1e6
        else:
            value['pendingForMs'] = None
        return value

    def remember(self, row):
        if row['_key'] in self.recent_keys:
            return
        if len(self.rows) == self.rows.maxlen:
            self.recent_keys.remove(self.rows.popleft()['_key'])
        self.rows.append(row)
        self.recent_keys.add(row['_key'])

    def changed(self, row):
        self.remember(row)
        row['revision'] += 1
        event = self.snapshot_row(row)
        event['snapshotMs'] = time.time_ns() / 1e6
        if len(self.events) == self.events.maxlen:
            self.dropped_events += 1
        self.events.append(event)

    def snapshot(self, limit=60):
        rows = [self.snapshot_row(row) for row in self.rows]
        pending = [self.snapshot_row(row) for row in self.active.values()]
        stats = {}
        for view in {row['view'] for row in rows}:
            subset = [row for row in rows if row['view'] == view]
            stats[view] = {field: distribution([row[field] for row in subset if row[field] is not None])
                           for field in ('assembleAgeMs', 'waitSendMs', 'sendAwaitMs')}
        return {'runId': self.run_id, 'serverNowMs': time.time_ns()/1e6,
                'droppedEvents': self.dropped_events, 'traceMisses': self.trace_misses,
                'logError': self.log_error, 'stats': stats, 'pending': pending,
                'rows': rows[-limit:]}

    def _write(self, events):
        # Runs in one worker thread; no file I/O in the video receive/send path.
        self.output.parent.mkdir(parents=True, exist_ok=True)
        text = ''.join(json.dumps(event, ensure_ascii=False, allow_nan=False)+'\n' for event in events)
        if self.output.exists() and self.output.stat().st_size + len(text.encode()) > 10_000_000:
            self.output.replace(self.output.with_name(self.output.name+'.1'))
        with self.output.open('a') as file:
            file.write(text)

    async def _writer(self):
        while True:
            try:
                await asyncio.wait_for(self.stop.wait(), 1)
            except asyncio.TimeoutError:
                pass
            events = list(self.events)
            self.events.clear()
            if events:
                try:
                    await asyncio.to_thread(self._write, events)
                    self.log_error = None
                except OSError as error:
                    self.log_error = str(error)
                    self.dropped_events += len(events)
            if self.stop.is_set():
                return


class VideoConnectionTiming:
    def __init__(self, recorder, view, number):
        self.recorder = recorder
        self.view = view
        self.number = number
        self.assembled_rows = {}

    def assembled(self, frame, wall_ns, mono_ns):
        row = {'kind': 'server-video-timing', 'runId': self.recorder.run_id,
               'connection': self.number, 'view': self.view,
               'timestampUs': frame.timestamp_ns // 1000, 'frameIndex': frame.frame_index,
               'payloadBytes': len(frame.payload), 'keyframe': frame.keyframe,
               'width': frame.width, 'height': frame.height, 'layout': frame.layout,
               't0': frame.timestamp_ns/1e6, 's1': wall_ns/1e6, 's2': None, 's3': None,
               'assembleAgeMs': (wall_ns-frame.timestamp_ns)/1e6,
               'waitSendMs': None, 'sendAwaitMs': None, 'status': 'assembled',
               'errorType': None, 'revision': 0, '_s1mono': mono_ns, '_s2mono': None,
               '_key': (self.number, frame.timestamp_ns)}
        self.assembled_rows[frame.timestamp_ns] = row
        self.recorder.active[row['_key']] = row
        self.recorder.changed(row)

    def take(self, frame):
        row = self.assembled_rows.pop(frame.timestamp_ns, None)
        if row is None:
            self.recorder.trace_misses += 1
        return row

    def config_start(self, row):
        if row is not None:
            row['configStartMs'] = time.time_ns()/1e6
            row['status'] = 'config-send'
            self.recorder.changed(row)

    def config_end(self, row, error=None):
        if row is not None:
            row['configEndMs'] = time.time_ns()/1e6
            row['status'] = 'config-error' if error else 'ready'
            if error: self.recorder.active.pop(row['_key'], None)
            row['errorType'] = type(error).__name__ if error else None
            self.recorder.changed(row)

    def sending(self, row):
        if row is not None:
            row['s2'] = time.time_ns()/1e6
            row['_s2mono'] = time.perf_counter_ns()
            row['waitSendMs'] = (row['_s2mono']-row['_s1mono'])/1e6
            row['status'] = 'sending'
            self.recorder.changed(row)

    def sent(self, row, error=None):
        wall, mono = time.time_ns(), time.perf_counter_ns()
        if row is not None:
            row['s3'] = wall/1e6
            row['sendAwaitMs'] = (mono-row['_s2mono'])/1e6
            row['status'] = 'send-error' if error else 'sent'
            self.recorder.active.pop(row['_key'], None)
            row['errorType'] = type(error).__name__ if error else None
            self.recorder.changed(row)

    def skipped(self, row, reason):
        if row is not None:
            row['status'] = reason
            self.recorder.active.pop(row['_key'], None)
            self.recorder.changed(row)

    def close(self):
        for row in list(self.recorder.active.values()):
            if row['connection'] == self.number:
                self.skipped(row, 'connection-closed')
        self.assembled_rows.clear()
