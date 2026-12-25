// njs. Never inspect payloads, URIs, cookies or client addresses.
import fs from 'fs';

const dir = '/var/lib/polygon-metrics/';
const live = ngx.shared.polygon_live;
const counts = ngx.shared.polygon_counts;
const edges = ngx.shared.polygon_edges;

function id(r) {
    return r.variables.polygon_id;
}

function socketKey(r) {
    return ngx.worker_id + ':' + r.variables.pid + ':' + r.variables.connection;
}

function problem() {
    try { live.set('loss', String(Date.now())); } catch (_) { ngx.log(ngx.WARN, 'metrics capacity'); }
}

function edge(app, delta, ms) {
    const seq = counts.incr('sequence', 1, 0);
    edges.add(String(seq), [Date.now(), app, delta, ms].join(' '));
}

function opened(r) {
    try {
        const app = id(r);
        if (!app || r.status !== 101 || (r.headersIn.Upgrade || '').toLowerCase() !== 'websocket') return;
        if (live.add(socketKey(r), app + ' ' + Date.now())) edge(app, 1, 0);
    } catch (_) { problem(); }
}

function finished(r) {
    try {
        const app = id(r);
        if (!app) return '0';
        const v = r.variables;
        const prefix = Math.floor(Date.now() / 5000) + ' ' + app + ' ';
        function add(key, value) { counts.incr(prefix + key, value, 0); }
        if (r.status === 101) {
            const record = live.pop(socketKey(r));
            if (record) edge(app, -1, Date.now() - Number(record.split(' ')[1]));
            return '0';
        }
        if (v.polygon_stopped === '1') { add('stopped', 1); return '0'; }
        if ((r.headersIn.Upgrade || '').toLowerCase() === 'websocket') {
            add('failed_ws', 1);
            return '0';
        }
        add('requests', 1);
        if (r.status === 499) add('cancelled', 1);
        else if (r.status >= 500) add('errors', 1);
        else if (r.status >= 400) add('client_errors', 1);
        add('incoming', Number(v.request_length) || 0);
        add('outgoing', Number(v.bytes_sent) || 0);
        const elapsed = Math.round(Number(v.request_time) * 1000);
        const bounds = [5,10,25,50,100,200,300,500,750,1000,2000,5000,10000,30000,60000];
        let n = 0;
        while (n < bounds.length && elapsed > bounds[n]) n++;
        add('ms' + (bounds[n] || 'Over'), 1);
    } catch (_) { problem(); }
    return '0';
}

// Only worker 0 writes; shared memory spans reloads. Closed windows are immutable.
function publish() {
    const now = Date.now();
    const slot = Math.floor(now / 5000);
    if (!counts.add('writer' + slot, 1)) return;
    try {
        const sockets = {}, known = {};
        const records = live.items(50000);
        for (let i = 0; i < records.length; i++) {
            const item = records[i];
            const key = item[0], record = item[1];
            if (key.indexOf(':') < 0) continue;
            const process = key.split(':')[1];
            const app = record.split(' ')[0];
            if (!(process in known)) {
                try { fs.accessSync('/proc/' + process); known[process] = true; }
                catch (_) { known[process] = false; }
            }
            if (!known[process]) {
                if (live.delete(key)) { edge(app, -1, -1); problem(); }
                continue;
            }
            sockets[app] = (sockets[app] || 0) + 1;
        }
        const batch = counts.items(50000).filter(pair =>
            pair[0].indexOf(' ') > 0 && Number(pair[0].split(' ')[0]) < slot);
        const events = edges.items(50000).sort((a,b) => Number(a[0]) - Number(b[0]));
        const data = {at:now, sockets, batch, events, loss:Number(live.get('loss') || 0)};
        const path = dir + 'sample-' + (slot % 720);
        fs.writeFileSync(path + '.tmp', JSON.stringify(data));
        fs.renameSync(path + '.tmp', path + '.json');
        batch.forEach(entry => counts.delete(entry[0]));
        events.forEach(entry => edges.delete(entry[0]));
    } catch (_) {
        problem();
        ngx.log(ngx.WARN, 'telemetry snapshot failed');
    }
}

export default {opened, finished, publish};
