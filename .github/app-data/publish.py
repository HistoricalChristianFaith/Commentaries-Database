#!/usr/bin/env python3
"""Build, check and publish the iPhone app's data. Run by the "Publish app data" workflow; see README.md.

    python3 publish.py --dry-run              # build and check, publish nothing
    python3 publish.py --publish              # needs GITHUB_TOKEN

Phones read v1/manifest.json on the app-data branch, which names one file in one release. That manifest is
written last, in one step, and only if nobody else has written it since this run began. So whatever fails
before it leaves phones with the version they had.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

import check_app_db
from build_app_db import FORMAT, UNIT, BuildError, build, open_readonly
from github_api import GitHub, GitHubError
from xz_file import XzError, compress, unpack

DATA_REPO = 'HistoricalChristianFaith/Commentaries-Database'
KJV_REPO = 'HistoricalChristianFaith/Commentaries-Interface'
BRANCH = 'app-data'
MANIFEST = 'v1/manifest.json'
TAG = re.compile(r'app-data-(\d{8})')
KEEP = 3
# The app refuses anything larger (HCFInstall, Manifest.swift).
MAX_DOWNLOAD = 512 << 20
MAX_UNPACKED = 3 << 30
MAX_MANIFEST = 64 << 10


class Stop(Exception):
    """Publishing stopped, and phones keep the version they have."""


class Unsure(Exception):
    """The last step got no answer, so the new version may be out."""


class Previous:
    """What phones are offered now. No manifest means nothing was ever published."""

    def __init__(self, head=None, manifest=None):
        self.head, self.manifest = head, manifest

    @property
    def version(self):
        return self.manifest['data_version'] if self.manifest else None


# ---- what is published now

def read_previous(github):
    ref = github.get(f'git/ref/heads/{BRANCH}', missing_is_none=True)
    if ref is None:
        return Previous()
    head = ref['object']['sha']
    try:
        manifest = json.loads(github.raw(f'contents/{MANIFEST}?ref={head}'))
        file, version = manifest['file'], manifest['data_version']
        if not (type(version) is int and 10_000_000 <= version < 99_999_999 and re.fullmatch('[0-9a-f]{64}', file['sha256'])
                and 0 < file['bytes'] <= MAX_DOWNLOAD and 0 < file['unpacked_bytes'] <= MAX_UNPACKED and file['url']):
            raise ValueError('impossible values')
    except (GitHubError, ValueError, KeyError, TypeError) as error:
        raise Stop(f'{MANIFEST} on the {BRANCH} branch cannot be read: {error}. Without it the last version number is '
                   f'unknown. If the file is damaged, restore it from the history of that branch.') from None
    return Previous(head, manifest)


def app_releases(github):
    """{version: release} for the prereleases this script made, drafts included."""
    return {int(m[1]): r for r in github.get_all('releases') if r['prerelease'] and (m := TAG.fullmatch(r['tag_name']))}


def taken_versions(github):
    """Numbers used by a release or a tag, even one that was never announced."""
    tags = [r['ref'].removeprefix('refs/tags/') for r in github.get_all('git/matching-refs/tags/app-data-')]
    names = tags + [r['tag_name'] for r in github.get_all('releases')]
    return {int(m[1]) for name in names if (m := TAG.fullmatch(name))}


def choose_version(today, previous, taken):
    version = max(int(today.strftime('%Y%m%d')), (previous or 0) + 1)
    # A number is never used twice, so an address never leads to two different files.
    while version in taken:
        version += 1
    return version


def download_previous(github, previous, folder):
    file, archive, database = previous.manifest['file'], folder / 'previous.xz', folder / 'previous.sqlite'
    try:
        found = github.download(file['url'], archive, file['bytes'])
        if found != (file['bytes'], file['sha256']):
            raise Stop(f'the published file has size and sha256 {found}, not what the manifest says')
        unpack(archive, file['unpacked_bytes'], database)
        with closing(open_readonly(database)) as db:
            if dict(db.execute('SELECT key, value FROM meta')).get('data_version') != str(previous.version):
                raise Stop('the published database has another version number inside')
    except GitHubError as error:
        if error.status != 404:
            raise
        raise Stop(f'the published file is gone: {error}') from None
    except XzError as error:
        raise Stop(f'the published file is damaged: {error}') from None
    return database


# ---- the new database

def git(repo, *args):
    result = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True)
    if result.returncode:
        raise Stop(f'git {" ".join(args)}: {result.stderr.strip()}')
    return result.stdout.strip()


def choose_commit(github, repo, wanted):
    """The full hash of the commit to build: what is checked out, or an older one that is part of it."""
    head = git(repo, 'rev-parse', 'HEAD')
    if not wanted:
        return head
    if not re.fullmatch('[0-9a-f]{7,40}', wanted):
        raise Stop(f'"{wanted}" is not a commit hash')
    commit = github.get(f'commits/{wanted}')['sha']
    if github.get(f'compare/{commit}...{head}')['status'] not in ('ahead', 'identical'):
        raise Stop(f'commit {wanted} is not part of master')
    if subprocess.run(['git', '-C', str(repo), 'cat-file', '-e', f'{commit}^{{commit}}'], capture_output=True).returncode:
        # Only the workflow's checkout is shallow. Don't make a complete one shallow.
        shallow = ['--depth=1'] if git(repo, 'rev-parse', '--is-shallow-repository') == 'true' else []
        git(repo, 'fetch', '--quiet', *shallow, 'origin', commit)
    return commit


def compile_commentaries(repo, commit, folder):
    """Runs that commit's own compile_data.py on an export of it, so nothing else in the folder gets in."""
    source, compiled = folder / 'source', folder / 'compiled.sqlite'
    source.mkdir()
    archive = subprocess.Popen(
        ['git', '-C', str(repo), 'archive', commit, '--', ':(glob)**/*.toml', 'compile_data.py', 'book_names.json'],
        stdout=subprocess.PIPE)
    subprocess.run(['tar', '-x', '-C', str(source)], stdin=archive.stdout, check=True)
    archive.stdout.close()
    if archive.wait() != 0:
        raise Stop(f'git archive of {commit} failed')
    environment = {k: v for k, v in os.environ.items() if k not in ('GITHUB_TOKEN', 'GH_TOKEN')}
    subprocess.run([sys.executable, 'compile_data.py', 'sqlite', '-o', str(compiled)], cwd=source, env=environment, check=True)
    return compiled


def download_kjv(github, folder):
    """The website's kjv.sqlite. Returns its path and the commit it is from."""
    site = GitHub(KJV_REPO, github.token, github.api, github.web, github.wait)
    commit = site.get('commits/master')
    entry = next((e for e in site.get(f'git/trees/{commit["sha"]}')['tree'] if e['path'] == 'kjv.sqlite'), None)
    if entry is None:
        raise Stop(f'{KJV_REPO} has no kjv.sqlite')
    data = site.raw(f'git/blobs/{entry["sha"]}')
    if hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest() != entry['sha']:
        raise Stop('kjv.sqlite did not download correctly')
    path = folder / 'kjv.sqlite'
    path.write_bytes(data)
    return path, commit['sha']


def content_hash(path):
    """Of everything a reader could notice: every table except meta, which holds the version and date."""
    digest = hashlib.sha256()
    with closing(open_readonly(path)) as db:
        for name, sql in db.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY name").fetchall():
            digest.update(f'{name} {sql}\n'.encode())
            if sql.startswith('CREATE TABLE') and name != 'meta':
                for row in db.execute(f'SELECT * FROM "{name}" ORDER BY 1, 2'):
                    digest.update(repr(row).encode())
    return digest.hexdigest()


def other_changes(new, old):
    """The checks compare commentaries only, so the summary says what happened to the other texts."""
    lines = []
    for name, table, place in (('KJV verses', 'bible_kjv', 'location'), ('AI summaries', 'verse_summary', 'location_start')):
        def texts(path):
            with closing(open_readonly(path)) as db:
                return {(b, l, e): t for b, l, e, t in db.execute(
                    f'SELECT b.name, t.{place}, t.{"location_end" if table == "verse_summary" else place}, t.text '
                    f'FROM {table} t JOIN book b ON b.id = t.book_id')}
        now, before = texts(new), texts(old)
        gone = [f'{b} {l // UNIT}:{l % UNIT}' for b, l, _ in sorted(before.keys() - now.keys())]
        changed = sum(before[k] != now[k] for k in before.keys() & now.keys())
        lines.append(f'- {name}: {len(before):,} to {len(now):,}, {changed:,} with different text'
                     + (f'. **Gone:** {", ".join(gone[:20])}' if gone else ''))
    return '\n'.join(lines)


# ---- publishing

def make_manifest(github, version, commit, published, size, sha256, unpacked_bytes, counts):
    url = f'{github.web}/{github.repo}/releases/download/app-data-{version}/commentaries-{version}.sqlite.xz'
    text = json.dumps({
        'format': FORMAT, 'data_version': version, 'source_commit': commit[:10], 'published': published,
        'file': {'url': url, 'bytes': size, 'sha256': sha256, 'unpacked_bytes': unpacked_bytes}, 'counts': counts,
    }, indent=2) + '\n'
    if size > MAX_DOWNLOAD or unpacked_bytes > MAX_UNPACKED or len(text.encode()) > MAX_MANIFEST:
        raise Stop(f'larger than the app accepts: {size:,} bytes, {unpacked_bytes:,} unpacked')
    return text


class Release:
    """One prerelease. It starts as a draft, which nobody else can see, and gets its tag when it is complete."""

    def __init__(self, github, version, target):
        self.github, self.tag, self.was_shown = github, f'app-data-{version}', False
        self.id, draft = None, github.call('POST', 'releases', {
            'tag_name': self.tag, 'target_commitish': target, 'name': f'App data {version}', 'draft': True,
            'prerelease': True, 'make_latest': 'false',
            'body': 'Data for the iPhone app, published by a workflow. Looking for the commentaries as a database? '
                    'Use commentaries.sqlite in the "latest" release.'})
        self.id, self.upload_url = draft['id'], draft['upload_url'].split('{')[0]

    def upload(self, archive, name, size, sha256):
        with open(archive, 'rb') as body:
            asset = self.github.call('POST', f'{self.upload_url}?name={name}', body, headers={
                'Content-Type': 'application/x-xz', 'Content-Length': str(size)})
        if asset['size'] != size or asset.get('digest') not in (None, f'sha256:{sha256}'):
            raise Stop(f'GitHub stored something else: {asset["size"]} bytes, {asset.get("digest")}')

    def show(self):
        shown = self.github.call('PATCH', f'releases/{self.id}', {'draft': False, 'prerelease': True, 'make_latest': 'false'})
        self.was_shown = True
        if shown['draft'] or not shown['prerelease'] or shown['tag_name'] != self.tag:
            raise Stop(f'GitHub did not make {self.tag} a prerelease')
        latest = self.github.get('releases/latest', missing_is_none=True)
        # main.yml deletes whatever this is on every push.
        if latest and latest['id'] == self.id:
            raise Stop(f'GitHub calls {self.tag} the latest release')

    def delete(self):
        """By id, and the tag only if this release made it: another run may own a tag of the same name."""
        self.github.call('DELETE', f'releases/{self.id}')
        if self.was_shown:
            self.github.call('DELETE', f'git/refs/tags/{self.tag}')


def prepare_commit(github, previous, text, version):
    """A commit with the new manifest, which nothing refers to yet. Its parent is the state this run began with."""
    tree = {'tree': [{'path': MANIFEST, 'mode': '100644', 'type': 'blob', 'content': text}]}
    if previous.head:
        tree['base_tree'] = github.get(f'git/commits/{previous.head}')['tree']['sha']
    return github.call('POST', 'git/commits', {
        'message': f'App data {version}', 'tree': github.call('POST', 'git/trees', tree)['sha'],
        'parents': [previous.head] if previous.head else []})['sha']


def switch(github, previous, commit):
    """The one step that phones notice. GitHub refuses it if the branch has moved on since this run began."""
    if previous.head:
        github.call('PATCH', f'git/refs/heads/{BRANCH}', {'sha': commit, 'force': False})
    else:
        github.call('POST', 'git/refs', {'ref': f'refs/heads/{BRANCH}', 'sha': commit})


def is_live(github, text):
    try:
        ref = github.get(f'git/ref/heads/{BRANCH}', missing_is_none=True)
        return bool(ref) and github.raw(f'contents/{MANIFEST}?ref={ref["object"]["sha"]}') == text.encode()
    except GitHubError:
        return False


def release_and_announce(github, previous, archive, text, target, folder):
    manifest = json.loads(text)
    version, file = manifest['data_version'], manifest['file']
    release = Release(github, version, target)

    def clean_up():
        try:
            release.delete()
        except GitHubError as error:
            print(f'::warning::{release.tag} could not be removed, which does no harm: {one_line(error)}')

    try:
        release.upload(archive, file['url'].rsplit('/', 1)[1], file['bytes'], file['sha256'])
        release.show()
        found = github.download(file['url'], folder / 'uploaded.xz', file['bytes'], retry_missing=True)
        if found != (file['bytes'], file['sha256']):
            raise Stop(f'the uploaded file downloads with size and sha256 {found}')
        commit = prepare_commit(github, previous, text, version)
    except BaseException:
        clean_up()
        raise
    # From here on the release is deleted only if GitHub clearly refused: phones may already be told to download it.
    try:
        switch(github, previous, commit)
    except GitHubError as error:
        if error.was_refused:
            clean_up()
            raise Stop(f'another run published meanwhile, or the {BRANCH} branch is protected: {error}') from None
        if not is_live(github, text):
            raise Unsure(f'GitHub did not answer when the manifest was written: {error}. If {MANIFEST} on the {BRANCH} '
                         f'branch does not say {version}, run this again') from None


def prune(github, version, previous):
    """Deletes app data prereleases beyond the newest three. Returns what it deleted.

    The version before this one stays too, whatever else there is: a phone may be downloading it."""
    named = read_previous(github).version
    releases, deleted = app_releases(github), []
    keep = set(sorted(releases)[-KEEP:]) | {version, previous.version, named}
    for old in sorted(releases.keys() - keep):
        github.call('DELETE', f'releases/{releases[old]["id"]}')
        if not releases[old]['draft']:
            github.call('DELETE', f'git/refs/tags/app-data-{old}')
        deleted.append(old)
    return deleted


# ---- the whole run

def one_line(text):
    return ' '.join(str(text).split())


def run(github, repo, folder, page, dry_run, override=None, commit=None, today=None, books=None, wanted=None):
    """Adds what it finds to `page`, a list of paragraphs. The first says how it ended."""
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    target, commit = git(repo, 'rev-parse', 'HEAD'), choose_commit(github, repo, commit)
    previous = read_previous(github)
    old = None
    if previous.manifest:
        try:
            old = download_previous(github, previous, folder)
        except Stop as error:
            # Otherwise a release deleted by hand would block every later one.
            if not override:
                raise Stop(f'{error}. To publish without comparing, give an override reason') from None
            page.append(f'**Not compared with version {previous.version}:** {one_line(error)}. Override reason: {override}')
    elif len(shown := [v for v, r in app_releases(github).items() if not r['draft']]) > 1 and not override:
        raise Stop(f'the {BRANCH} branch is gone, but there are releases {sorted(shown)}. Restore the branch, or give an '
                   f'override reason to start again without comparing')

    version = choose_version(today, previous.version, taken_versions(github))
    kjv, kjv_commit = download_kjv(github, folder)
    new, published = folder / 'app.sqlite', today.isoformat()
    result = build(compile_commentaries(repo, commit, folder), kjv, new, version, commit[:10], published, books=books)
    if old and content_hash(new) == content_hash(old):
        page.insert(0, f'**Nothing has changed since version {previous.version}**, so nothing was published.')
        return None

    checks, now, before = check_app_db.run_checks(new, old, wanted)
    publish, message = check_app_db.verdict(checks, override)
    page.append(check_app_db.summary(checks, now, before, message))
    if old and now:
        page.append(other_changes(new, old))
    page.append(f'KJV text from Commentaries-Interface commit {kjv_commit[:10]}. Hidden summaries: {result["hidden_summaries"]}.')
    page.append('\n'.join(f'- Note: {note}' for note in result['notes']))
    if not publish:
        raise Stop('a check failed, see below')

    archive = folder / f'commentaries-{version}.sqlite.xz'
    size, sha256 = compress(new, archive)
    with open(new, 'rb') as f:
        if unpack(archive, new.stat().st_size) != hashlib.file_digest(f, 'sha256').hexdigest():
            raise Stop('the compressed file does not unpack to the same database')
    text = make_manifest(github, version, commit, published, size, sha256, new.stat().st_size, result['counts'])
    (folder / 'manifest.json').write_text(text, encoding='utf-8')
    page.append(f'## Manifest\n\n```json\n{text}```')
    if dry_run:
        page.insert(0, f'**Dry run: nothing was published.** Version {version} is ready ({size:,} bytes to download).')
        return version

    release_and_announce(github, previous, archive, text, target, folder)
    page.insert(0, f'**Published version {version}** ({size:,} bytes to download). Phones see it within minutes, at their daily check.')
    try:
        if deleted := prune(github, version, previous):
            page.append(f'Old releases deleted: {", ".join(map(str, deleted))}.')
    except (GitHubError, Stop) as error:
        # The new version is out. The next run tidies up.
        print(f'::warning::Old releases were not deleted: {one_line(error)}')
        page.append(f'Old releases were not deleted, which does no harm: {one_line(error)}')
    return version


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--dry-run', action='store_true', help='build and check, publish nothing')
    mode.add_argument('--publish', action='store_true')
    parser.add_argument('--override', metavar='REASON', default='', help='publish despite the limits, recording why')
    parser.add_argument('--commit', default='', help='build this older commit of master instead of the one checked out')
    parser.add_argument('--work', type=Path, help='a new folder to leave the files in; default: a temporary one')
    args = parser.parse_args(argv)
    token = os.environ.get('GITHUB_TOKEN')
    if args.publish and not token:
        parser.error('--publish needs GITHUB_TOKEN')
    github = GitHub(os.environ.get('GITHUB_REPOSITORY') or DATA_REPO, token,
                    os.environ.get('GITHUB_API_URL') or 'https://api.github.com',
                    os.environ.get('GITHUB_SERVER_URL') or 'https://github.com', may_write=args.publish)
    page, status = [], 1
    with tempfile.TemporaryDirectory(prefix='app-data-') as temporary:
        if args.work:
            args.work.mkdir(parents=True)
        try:
            run(github, Path(__file__).resolve().parents[2], (args.work or Path(temporary)).resolve(), page, args.dry_run,
                args.override.strip() or None, args.commit.strip() or None)
            status = 0
        except (Stop, BuildError, XzError, GitHubError, OSError, subprocess.CalledProcessError) as error:
            page.insert(0, f'**Stopped: nothing was published, and phones keep the version they have.**\n\n{error}')
            print(f'::error::{one_line(error)}')
        except Unsure as error:
            page.insert(0, f'**It is not clear whether this was published.** Either way, phones have a working version.\n\n{error}')
            print(f'::error::{one_line(error)}')
    text = '\n\n'.join(p for p in page if p) + '\n'
    print(text)
    if path := os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(path, 'a', encoding='utf-8') as f:
            f.write(text)
    return status


if __name__ == '__main__':
    sys.exit(main())
