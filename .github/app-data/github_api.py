"""The few GitHub requests publish.py needs, with nothing but Python's own library."""
import hashlib
import http.client
import json
import time
import urllib.error
import urllib.request

CHUNK = 1 << 20


class GitHubError(Exception):
    """status is None when there was no answer, so nobody knows whether the request was carried out."""

    def __init__(self, what, status=None):
        super().__init__(what)
        self.status = status

    @property
    def was_refused(self):
        return self.status is not None and 400 <= self.status < 500 and self.status != 408


class GitHub:
    def __init__(self, repo, token=None, api='https://api.github.com', web='https://github.com', wait=5, may_write=False):
        self.repo, self.token, self.api, self.web = repo, token, api.rstrip('/'), web.rstrip('/')
        self.wait, self.may_write = wait, may_write

    def open(self, method, url, body=None, headers=None, attempts=1):
        """Only questions are ever repeated: a repeated change could be made twice."""
        for attempt in range(attempts):
            if attempt:
                time.sleep(self.wait * attempt)
            request = urllib.request.Request(url, body, {'User-Agent': 'app-data-publisher', **(headers or {})}, method=method)
            try:
                return urllib.request.urlopen(request, timeout=120)
            except urllib.error.HTTPError as error:
                detail = error.read(500).decode('utf-8', 'replace')
                problem = GitHubError(f'{method} {url}: {error.code} {detail}', error.code)
                if error.code < 500 and error.code != 429:
                    break
            except (OSError, http.client.HTTPException) as error:
                problem = GitHubError(f'{method} {url}: {error!r}')
        raise problem

    def call(self, method, path, body=None, accept='application/vnd.github+json', raw=False, headers=None):
        """path is inside this repository, unless it is a whole address."""
        if method != 'GET' and not self.may_write:
            raise GitHubError(f'{method} {path}: a dry run changes nothing')
        url = path if path.startswith(('https:', 'http:')) else f'{self.api}/repos/{self.repo}/{path}'
        headers = {'Accept': accept, 'X-GitHub-Api-Version': '2022-11-28', **(headers or {})}
        if self.token:
            headers['Authorization'] = f'Bearer {self.token}'
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        try:
            with self.open(method, url, body, headers, attempts=4 if method == 'GET' else 1) as response:
                data = response.read()
        except (OSError, http.client.HTTPException) as error:
            raise GitHubError(f'{method} {url}: {error!r}') from None
        return data if raw else json.loads(data) if data else None

    def get(self, path, missing_is_none=False, **options):
        try:
            return self.call('GET', path, **options)
        except GitHubError as error:
            if missing_is_none and error.status == 404:
                return None
            raise

    def get_all(self, path):
        found, page = [], 1
        while True:
            part = self.get(f'{path}?per_page=100&page={page}')
            found += part
            if len(part) < 100:
                return found
            page += 1

    def raw(self, path):
        return self.get(path, accept='application/vnd.github.raw+json', raw=True)

    def download(self, url, target, limit, retry_missing=False):
        """As a phone would, without signing in. Returns (size, sha256), and stops soon after `limit` bytes."""
        problem = None
        for attempt in range(4):
            if attempt:
                time.sleep(self.wait * attempt)
            digest, size = hashlib.sha256(), 0
            try:
                with self.open('GET', url) as response, open(target, 'wb') as out:
                    while size <= limit and (chunk := response.read(CHUNK)):
                        digest.update(chunk)
                        out.write(chunk)
                        size += len(chunk)
                    if size <= limit and response.length:
                        raise GitHubError(f'GET {url}: cut short after {size} bytes')
                return size, digest.hexdigest()
            except GitHubError as error:
                problem = error
                if error.was_refused and error.status != 429 and not (retry_missing and error.status == 404):
                    break
            except (OSError, http.client.HTTPException) as error:
                problem = GitHubError(f'GET {url}: {error!r}')
        raise problem
