"""A GitHub small enough to run inside the tests: real HTTP, with the parts of its API that publish.py uses."""
import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

REPO = 'HistoricalChristianFaith/Commentaries-Database'
SITE = 'HistoricalChristianFaith/Commentaries-Interface'


class Refuse(Exception):
    pass


class FakeGitHub:
    def __init__(self):
        self.refs, self.commits, self.trees, self.releases = {'refs/heads/master': 'm' * 40}, {}, {}, {}
        self.kjv, self.older = b'', {}   # older: commits of master, {any prefix: full hash}
        self.changes = []                # every request that is not a question, in order
        self.fault = None                # (nth change from now, 'before' | 'after')
        self.on_change = None            # called with the path before each change
        self.downloads = {}              # path -> bytes to serve instead
        self.next_id = 100
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *args):
                pass

            def handle_any(self):
                body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
                path = urlsplit(self.path)
                query = {k: v[0] for k, v in parse_qs(path.query).items()}
                changes = self.command != 'GET'
                if changes:
                    assert self.headers['Authorization'] == 'Bearer secret'
                    if fake.on_change:
                        fake.on_change(f'{self.command} {path.path}')
                    fake.changes.append(f'{self.command} {path.path}')
                fault = changes and fake.fault and fake.fault[0] == len(fake.changes) and fake.fault[1]
                if fault == 'before':
                    return self.answer(503, b'{}')
                try:
                    status, data = fake.respond(self.command, path.path, query, body, self.headers.get('Accept', ''))
                except KeyError:
                    status, data = 404, b'{}'
                except Refuse as error:
                    status, data = 422, str(error).encode()
                if fault == 'after':
                    self.close_connection = True
                    return self.connection.shutdown(2)
                self.answer(status, data)

            do_GET = do_POST = do_PATCH = do_DELETE = handle_any

            def answer(self, status, data):
                self.send_response(status)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def new(self, kind, value):
        key = hashlib.sha1(json.dumps([kind, value, len(kind)], sort_keys=True).encode()).hexdigest()
        getattr(self, kind)[key] = value
        return key

    def file(self, branch, path):
        return self.trees[self.commits[self.refs[f'refs/heads/{branch}']]['tree']][path]

    def respond(self, method, path, query, body, accept):
        if m := re.fullmatch(rf'/{REPO}/releases/download/([^/]+)/([^/]+)', path):
            if path in self.downloads:
                return 200, self.downloads[path]
            shown = {r['tag_name']: r for r in self.releases.values() if not r['draft'] and f'refs/tags/{r["tag_name"]}' in self.refs}
            return 200, shown[m[1]]['files'][m[2]]
        if m := re.fullmatch(r'/uploads/(\d+)', path):
            release = self.releases[int(m[1])]
            release['files'][query['name']] = body
            return self.json({'size': len(body), 'digest': f'sha256:{hashlib.sha256(body).hexdigest()}'}, 201)
        if path.startswith(f'/repos/{SITE}/'):
            return self.site(path.removeprefix(f'/repos/{SITE}/'))
        path = path.removeprefix(f'/repos/{REPO}/')
        body = json.loads(body) if body else {}

        if m := re.fullmatch(r'git/ref/(.+)', path):
            return self.json({'object': {'sha': self.refs[f'refs/{m[1]}']}})
        if m := re.fullmatch(r'git/matching-refs/(.+)', path):
            return self.page([{'ref': r} for r in sorted(self.refs) if r.startswith(f'refs/{m[1]}')], query)
        if m := re.fullmatch(r'contents/(.+)', path):
            assert accept == 'application/vnd.github.raw+json'
            return 200, self.trees[self.commits[query['ref']]['tree']][m[1]].encode()
        if method == 'GET' and (m := re.fullmatch(r'git/commits/(.+)', path)):
            return self.json({'tree': {'sha': self.commits[m[1]]['tree']}})
        if path == 'git/trees':
            files = dict(self.trees[body['base_tree']]) if 'base_tree' in body else {}
            return self.json({'sha': self.new('trees', files | {e['path']: e['content'] for e in body['tree']})}, 201)
        if path == 'git/commits':
            return self.json({'sha': self.new('commits', {'tree': body['tree'], 'parents': body['parents']})}, 201)
        if path == 'git/refs':
            if body['ref'] in self.refs:
                raise Refuse('Reference already exists')
            self.refs[body['ref']] = body['sha']
            return self.json({}, 201)
        if m := re.fullmatch(r'git/(refs/.+)', path):
            if method == 'DELETE':
                del self.refs[m[1]]
                return 204, b''
            if self.refs[m[1]] not in self.commits[body['sha']]['parents'] and not body['force']:
                raise Refuse('Update is not a fast forward')
            self.refs[m[1]] = body['sha']
            return self.json({})
        if m := re.fullmatch(r'commits/(.+)', path):
            return self.json({'sha': self.older[m[1]]})
        if m := re.fullmatch(r'compare/(.+)\.\.\.(.+)', path):
            return self.json({'status': 'ahead' if m[1] in self.older.values() else 'diverged'})

        if path == 'releases/latest':
            full = [r for r in self.releases.values() if not r['draft'] and not r['prerelease']]
            return self.release(full[-1]) if full else self.nothing()
        if path == 'releases' and method == 'GET':
            return self.page([self.shown(r) for r in reversed(self.releases.values())], query)
        if path == 'releases':
            self.next_id += 1
            self.releases[self.next_id] = {'id': self.next_id, 'files': {}, **body}
            return self.release(self.releases[self.next_id], 201)
        release = self.releases[int(re.fullmatch(r'releases/(\d+)', path)[1])]
        if method == 'DELETE':
            del self.releases[release['id']]
            return 204, b''
        if release['draft'] and body.get('draft') is False:
            if any(r['tag_name'] == release['tag_name'] and not r['draft'] for r in self.releases.values()):
                raise Refuse('already_exists')
            self.refs.setdefault(f'refs/tags/{release["tag_name"]}', release['target_commitish'])
        release.update(body)
        return self.release(release)

    def site(self, path):
        sha = hashlib.sha1(b'blob %d\0' % len(self.kjv) + self.kjv).hexdigest()
        if path == 'commits/master':
            return self.json({'sha': 's' * 40})
        if path.startswith('git/trees/'):
            return self.json({'tree': [{'path': 'kjv.sqlite', 'sha': sha}]})
        return (200, self.kjv) if path == f'git/blobs/{sha}' else self.nothing()

    def nothing(self):
        raise KeyError

    def shown(self, r):
        return {k: v for k, v in r.items() if k != 'files'} | {'upload_url': f'{self.url}/uploads/{r["id"]}{{?name,label}}'}

    def release(self, r, status=200):
        return self.json(self.shown(r), status)

    def json(self, value, status=200):
        return status, json.dumps(value).encode()

    def page(self, items, query):
        size, page = int(query['per_page']), int(query['page'])
        return self.json(items[(page - 1) * size:page * size])
