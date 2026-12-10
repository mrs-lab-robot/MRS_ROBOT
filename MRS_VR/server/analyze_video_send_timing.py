"""Join server S1-S3 records to headset T0-T5 by view and source timestamp."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

from video.timing import distribution

ROOT = Path(__file__).resolve().parents[1]


def read_jsonl(path):
    malformed = 0
    rows = []
    for file in (path.with_name(path.name+'.1'), path):
        if not file.exists():
            continue
        with file.open() as stream:
            for line in stream:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    # An active writer can leave the final line incomplete.
                    malformed += 1
    return rows, malformed


def analyze(server_events, client_batches, view='main', client_id=None, mode=None, since_ms=0):
    final = {}
    for row in server_events:
        if row.get('kind') != 'server-video-timing' or row.get('view') != view:
            continue
        key = (row['runId'], row['connection'], row['timestampUs'])
        if key not in final or row['revision'] > final[key]['revision']:
            final[key] = row
    by_source = defaultdict(list)
    for row in final.values():
        by_source[row['timestampUs']].append(row)
    joined = []
    unmatched = ambiguous = no_clock = 0
    for batch in client_batches:
        if (batch.get('serverReceivedMs', 0) < since_ms
                or (client_id and batch.get('clientId') != client_id)):
            continue
        for client in batch.get('samples', []):
            if client['view'] != view or (mode and client['mode'] != mode):
                continue
            candidates = by_source.get(round(client['t0'] * 1000), [])
            if not candidates:
                unmatched += 1
                continue
            if len(candidates) != 1:
                ambiguous += 1
                continue
            server = candidates[0]
            offset = client.get('offsetMs')
            if offset is None:
                no_clock += 1
            t1 = client['t1'] + offset if offset is not None else None
            joined.append({'clientId': batch.get('clientId'), 'view': view,
                           'timestampUs': server['timestampUs'], 'mode': client['mode'],
                           't0': server['t0'], 's1': server['s1'], 's2': server['s2'], 's3': server['s3'],
                           't1ServerMs': t1, 'clockErrorMs': client.get('clockErrorMs'),
                           's1_t0_ms': server['assembleAgeMs'], 's2_s1_ms': server['waitSendMs'],
                           's3_s2_ms': server['sendAwaitMs'],
                           't1_s2_ms': t1-server['s2'] if t1 is not None and server['s2'] is not None else None,
                           't1_s3_ms': t1-server['s3'] if t1 is not None and server['s3'] is not None else None,
                           't1_t0_ms': t1-server['t0'] if t1 is not None else None,
                           'status': server['status'], 'keyframe': server['keyframe'],
                           'payloadBytes': server['payloadBytes'], 'client': client})
    server_rows = [r for r in final.values() if r["s1"] >= since_ms]
    return {'view': view, 'matched': len(joined), 'unmatched': unmatched, 'ambiguous': ambiguous,
            'matchedWithoutClock': no_clock,
            'matchedStats': {key: distribution([r[key] for r in joined if r[key] is not None])
                             for key in ('s1_t0_ms', 's2_s1_ms', 's3_s2_ms', 't1_s2_ms', 't1_s3_ms', 't1_t0_ms')},
            'serverStatsIncludingUnmatched': {
                key: distribution([r[key] for r in server_rows if r[key] is not None])
                for key in ('assembleAgeMs', 'waitSendMs', 'sendAwaitMs')},
            'serverIncomplete': sum(r['s2'] is not None and r['s3'] is None for r in server_rows),
            'frames': joined}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server-log', type=Path, default=ROOT/'.runtime/video-server-timing.jsonl')
    parser.add_argument('--client-log', type=Path, default=ROOT/'.runtime/video-diagnostics.jsonl')
    parser.add_argument('--client-id')
    parser.add_argument('--mode', choices=['panel', 'immersive'])
    parser.add_argument('--view', choices=['main', 'left', 'right', 'stereo'], default='main')
    parser.add_argument('--since-ms', type=float, default=0)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    server, bad_server = read_jsonl(args.server_log)
    client, bad_client = read_jsonl(args.client_log)
    result = analyze(server, client, args.view, args.client_id, args.mode, args.since_ms)
    result['malformedLines'] = {'server': bad_server, 'client': bad_client}
    text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output:
        args.output.write_text(text+'\n')
    else:
        print(text)


if __name__ == '__main__':
    main()
