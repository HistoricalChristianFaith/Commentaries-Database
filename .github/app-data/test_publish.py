"""python3 -m pytest .github/app-data     (about 20 seconds; needs pytest and git)"""
import datetime
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import publish
import pytest
from fake_github import REPO, FakeGitHub
from github_api import GitHub, GitHubError
from publish import Stop, Unsure
from xz_file import XzError, compress, unpack

HERE = Path(__file__).resolve().parent
DAY = datetime.date(2027, 1, 15)
UNIT = 1_000_000
BOOKS = {'kjv_overrides': [], 'kjv_not_in_app': {}, 'books': [
    {'key': 'genesis', 'name': 'Genesis', 'testament': 'old', 'aliases': ['gen'], 'site_verse_counts': [3, 2]}]}
WANTED = {'verses': [['genesis', 1, 1, 'genesis 1:1']], 'chapter_commentaries': [['genesis', 1, 10]],
          'bible_searches': [['genesis', 5, 'genesis', 1, 1]], 'commentary_searches': [['word', 10, 'word']]}
# Stands in for the real one: the "commentaries" are a JSON list of [father, verse, text].
COMPILE = r'''
import hashlib, json, os, sqlite3, sys
assert 'GITHUB_TOKEN' not in os.environ
rows = json.load(open('Father/rows.toml'))
db = sqlite3.connect(sys.argv[3])
db.execute('CREATE TABLE father_meta (name, default_year, wiki_url, father_category, condemned_by_council, modern_author)')
db.execute('CREATE TABLE commentary (id, father_name, file_name, append_to_author_name, ts INTEGER, book, location_start INTEGER, '
           'location_end INTEGER, txt, source_url, source_title, quote_hash)')
db.execute('CREATE TABLE verse_summary (book, location_start INTEGER, location_end INTEGER, file_name, txt, generated, model)')
for name in {r[0] for r in rows}:
    db.execute('INSERT INTO father_meta VALUES (?, 400, NULL, NULL, 0, ?)', (name, name == 'Lewis'))
for father, verse, text in rows:
    db.execute('INSERT INTO commentary VALUES (NULL, ?, NULL, NULL, 400, ?, ?, ?, ?, NULL, NULL, ?)', (
        father, 'genesis', 1000000 + verse, 1000000 + verse, text, hashlib.sha256(text.encode()).hexdigest()[:16]))
db.commit()
'''


def rows(count=100, changed=0):
    return [['Basil', n % 3 + 1, f'{"changed" if n < changed else "original"} word number {n}'] for n in range(count)]


class World:
    """A repository of commentaries, a fake GitHub, and a phone."""

    def __init__(self, folder):
        self.folder, self.repo, self.github, self.runs = folder, folder / 'repo', FakeGitHub(), 0
        (self.repo / 'Father').mkdir(parents=True)
        (self.repo / 'compile_data.py').write_text(COMPILE)
        (self.repo / 'book_names.json').write_text('{}')
        self.git('init', '-q')
        self.write(rows())
        self.write_kjv()

    def git(self, *args):
        return publish.git(self.repo, '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false', *args)

    def write(self, data):
        (self.repo / 'Father' / 'rows.toml').write_text(json.dumps(data))
        self.git('add', '.')
        self.git('commit', '-q', '--allow-empty', '-m', 'data')
        return self.git('rev-parse', 'HEAD')

    def write_kjv(self, word=''):
        path = self.folder / 'kjv.sqlite'
        path.unlink(missing_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute('CREATE TABLE bible_kjv (book, txt_location INTEGER, txt)')
            db.executemany('INSERT INTO bible_kjv VALUES (?, ?, ?)', [
                ('genesis', c * UNIT + v, f' genesis {c}:{v}{word if v > 1 else ""}') for c, n in ((1, 3), (2, 2)) for v in range(1, n + 1)])
            db.commit()
        self.github.kjv = path.read_bytes()

    def run(self, day=DAY, dry_run=False, **options):
        self.runs += 1
        work, self.page = self.folder / f'run{self.runs}', []
        work.mkdir()
        client = GitHub(REPO, 'secret', self.github.url, self.github.url, wait=0, may_write=not dry_run)
        return publish.run(client, self.repo, work, self.page, dry_run, today=day, books=BOOKS, wanted=WANTED, **options)

    def phone(self):
        """What a phone gets: None before the first release, otherwise a version whose file must be right."""
        if 'refs/heads/app-data' not in self.github.refs:
            return None
        manifest = json.loads(self.github.file('app-data', 'v1/manifest.json'))
        file, target = manifest['file'], self.folder / 'phone.xz'
        found = GitHub(REPO, wait=0).download(file['url'], target, file['bytes'])
        assert found == (file['bytes'], file['sha256'])
        database = self.folder / 'phone.sqlite'
        unpack(target, file['unpacked_bytes'], database)
        with closing(sqlite3.connect(database)) as db:
            assert dict(db.execute('SELECT * FROM meta')) == {k: str(manifest[k]) for k in (
                'format', 'data_version', 'source_commit', 'published')}
            assert db.execute('SELECT count(*) FROM commentary').fetchone()[0] == manifest['counts']['commentary']
        return manifest['data_version']

    def tags(self):
        return sorted(r.removeprefix('refs/tags/') for r in self.github.refs if r.startswith('refs/tags/'))

    def releases(self):
        return sorted(r['tag_name'] for r in self.github.releases.values())

    def fail(self, nth, how):
        self.github.fault = (len(self.github.changes) + nth, how)


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setenv('GITHUB_TOKEN', 'secret')
    monkeypatch.setattr(publish, 'compress', lambda source, target: compress(source, target, preset=0))


@pytest.fixture
def world(tmp_path):
    made = World(tmp_path)
    yield made
    made.github.server.shutdown()
    made.github.server.server_close()


# ---- runs that work

def test_first_release(world):
    # main.yml's release, a person's prerelease, and our own from the past
    world.github.respond('POST', f'/repos/{REPO}/releases', {}, json.dumps(
        {'tag_name': 'latest', 'draft': False, 'prerelease': False}).encode(), '')
    assert world.run() == 20270115 == world.phone()
    assert 'Published version 20270115' in world.page[0] and 'nothing to compare with' in world.page[1]
    release = list(world.github.releases.values())[1]
    assert release['prerelease'] and not release['draft'] and release['make_latest'] == 'false'
    commit = world.github.commits[world.github.refs['refs/heads/app-data']]
    assert commit['parents'] == [] and list(world.github.trees[commit['tree']]) == ['v1/manifest.json']
    # The manifest is the very last thing that changes.
    assert world.github.changes[-1].endswith('/git/refs')
    assert json.loads(world.github.file('app-data', 'v1/manifest.json'))['source_commit'] == world.git('rev-parse', 'HEAD')[:10]


def test_the_next_release_follows_on_the_branch(world):
    world.run()
    first = world.github.refs['refs/heads/app-data']
    world.write(rows(101))
    assert world.run(datetime.date(2027, 2, 1)) == 20270201 == world.phone()
    assert world.github.commits[world.github.refs['refs/heads/app-data']]['parents'] == [first]
    assert any('| Commentaries | 100 | 101 |' in p for p in world.page)


def test_unchanged_publishes_nothing(world):
    world.run()
    world.write(rows())  # another commit, the same texts
    before = len(world.github.changes)
    assert world.run(datetime.date(2027, 2, 1)) is None
    assert 'Nothing has changed since version 20270115' in world.page[0]
    assert len(world.github.changes) == before and world.phone() == 20270115


def test_a_new_kjv_alone_is_a_change(world):
    world.run()
    world.write_kjv(' corrected')
    assert world.run() == 20270116 == world.phone()
    assert any('KJV verses: 5 to 5, 3 with different text' in p for p in world.page)
    kjv = sqlite3.connect(world.folder / 'kjv.sqlite')
    kjv.execute('DELETE FROM bible_kjv WHERE txt_location = 2000002')
    kjv.commit()
    kjv.close()
    world.github.kjv = (world.folder / 'kjv.sqlite').read_bytes()
    with pytest.raises(Stop, match='check failed'):  # one search finds a verse less than it should
        world.run()
    assert any('KJV verses: 5 to 4, 0 with different text. **Gone:** Genesis 2:2' in p for p in world.page)


@pytest.mark.parametrize('today, previous, taken, expected', [
    (DAY, None, set(), 20270115),
    (DAY, 20270114, {20270114}, 20270115),
    (DAY, 20270115, {20270115}, 20270116),     # twice on one day
    (DAY, 20270116, {20270115, 20270116}, 20270117),
    (DAY, None, {20270115}, 20270116),         # left over from a run that failed
    (DAY, 20270114, {20270115, 20270116}, 20270117),
    (DAY, 20270131, set(), 20270132),          # a number, not a date
])
def test_version_choice(today, previous, taken, expected):
    assert publish.choose_version(today, previous, taken) == expected


def test_three_on_one_day(world):
    versions = []
    for n in range(3):
        world.write(rows(100 + n))
        versions.append(world.run())
    assert versions == [20270115, 20270116, 20270117] and world.phone() == 20270117


@pytest.mark.parametrize('published', [False, True])
def test_a_dry_run_changes_nothing(world, published):
    if published:
        world.run()
        world.write(rows(101))
    before = len(world.github.changes)
    assert world.run(dry_run=True) == (20270116 if published else 20270115)
    assert 'nothing was published' in world.page[0] and any('"data_version"' in p for p in world.page)
    assert len(world.github.changes) == before and world.phone() == (20270115 if published else None)
    with pytest.raises(GitHubError, match='dry run'):
        GitHub(REPO, 'secret', world.github.url).call('POST', 'releases', {})


# ---- checks, overriding and undoing

def test_a_failed_check_stops_and_an_override_publishes(world):
    world.run()
    world.write(rows(100, changed=30))
    before = len(world.github.changes)
    with pytest.raises(Stop, match='check failed'):
        world.run()
    assert any('**FAIL**' in p for p in world.page)
    assert len(world.github.changes) == before and world.phone() == 20270115
    assert world.run(override='Thirty were revised') == 20270116 == world.phone()
    assert any('Reason: Thirty were revised' in p for p in world.page)


def test_what_cannot_be_overridden(world):
    world.run()
    world.write([['Basil', 9_999_999, 'a verse in no chapter']])
    with pytest.raises(publish.BuildError):
        world.run(override='please')
    assert world.phone() == 20270115


def test_undo_with_an_older_commit(world):
    good = world.git('rev-parse', 'HEAD')
    world.run()
    world.write(rows(100, changed=10))
    world.run()
    world.github.older = {good[:10]: good}
    assert world.run(commit=good[:10]) == 20270117 == world.phone()
    assert json.loads(world.github.file('app-data', 'v1/manifest.json'))['source_commit'] == good[:10]
    assert any('10.00% of the previous release' in p for p in world.page)


@pytest.mark.parametrize('commit, message', [('master; rm', 'not a commit'), ('abcdef0', 'not part of master')])
def test_other_commits_are_refused(world, commit, message):
    other = world.git('rev-parse', 'HEAD')
    respond = world.github.respond
    world.github.older = {'abcdef0': other}
    world.github.respond = lambda m, path, *rest: (200, b'{"status": "diverged"}') if '/compare/' in path else respond(m, path, *rest)
    with pytest.raises(Stop, match=message):
        world.run(commit=commit)


def test_modern_authors_are_never_published(world):
    world.write(rows() + [['Lewis', 1, 'a modern word']])
    world.run()
    assert json.loads(world.github.file('app-data', 'v1/manifest.json'))['counts']['commentary'] == 100
    assert 'left out 1 commentaries by modern authors: Lewis' in '\n'.join(world.page)
    world.phone()
    assert b'a modern word' not in (world.folder / 'phone.sqlite').read_bytes()


def test_a_missing_published_file_needs_an_override(world):
    world.run()
    world.github.releases.clear()
    with pytest.raises(Stop, match='gone.*override'):
        world.run()
    assert world.run(override='deleted by hand') == 20270116 == world.phone()
    assert 'Not compared with version 20270115' in world.page[1]


@pytest.mark.parametrize('change', [lambda f: f[:-1], lambda f: b'x' + f[1:], lambda f: f + b'x'])
def test_a_damaged_published_file_is_noticed(world, change):
    world.run()
    path = next(iter(re.findall(r'"url": "http://[^/]+([^"]+)', world.github.file('app-data', 'v1/manifest.json'))))
    good = world.github.respond('GET', path, {}, b'', '')[1]
    world.github.downloads[path] = change(good)
    with pytest.raises(Stop, match='not what the manifest says'):
        world.run()


def test_a_damaged_manifest_stops(world):
    world.run()
    head = world.github.commits[world.github.refs['refs/heads/app-data']]
    head['tree'] = world.github.new('trees', {'v1/manifest.json': '{"data_version": 5}'})
    with pytest.raises(Stop, match='cannot be read'):
        world.run(override='an override does not help')


def test_a_lost_branch_does_not_pass_for_a_first_release(world):
    world.run()
    world.write(rows(101))
    world.run()
    del world.github.refs['refs/heads/app-data']
    with pytest.raises(Stop, match='branch is gone'):
        world.run()
    assert world.run(override='starting again') == 20270117 == world.phone()


# ---- failures halfway

CHANGES = ['draft', 'upload', 'publish', 'tree', 'commit', 'switch']


@pytest.mark.parametrize('how', ['before', 'after'])   # GitHub did nothing, or did it and the answer was lost
@pytest.mark.parametrize('nth', range(1, 7), ids=CHANGES)
@pytest.mark.parametrize('first', [True, False], ids=['first', 'later'])
def test_a_failure_at_every_change_and_the_rerun(world, first, nth, how):
    if not first:
        world.run()
        world.write(rows(101))
    old = world.phone()
    world.fail(nth, how)
    if (CHANGES[nth - 1], how) == ('switch', 'after'):
        assert world.run() == world.phone() != old    # it went through, and that was noticed
        return
    with pytest.raises((GitHubError, Unsure)):
        world.run()
    assert world.phone() == old
    left = world.tags()
    new = world.run()
    assert new == world.phone() and f'app-data-{new}' not in left


@pytest.mark.parametrize('change', [lambda f: f[:-1], lambda f: b'x' + f[1:], lambda f: f + b'x', None])
def test_a_bad_upload_is_never_announced(world, change):
    world.run()
    world.write(rows(101))
    path = f'/{REPO}/releases/download/app-data-20270116/commentaries-20270116.sqlite.xz'
    respond = world.github.respond

    def bad(method, where, *rest):
        if where != path:
            return respond(method, where, *rest)
        if change is None:
            raise KeyError
        return 200, change(respond(method, where, *rest)[1])
    world.github.respond = bad
    with pytest.raises((Stop, GitHubError)):
        world.run()
    world.github.respond = respond
    assert world.phone() == 20270115 and world.releases() == world.tags() == ['app-data-20270115']


def test_cancelled_while_uploading_cleans_up(world, monkeypatch):
    def cancelled(*args):
        raise KeyboardInterrupt
    monkeypatch.setattr(publish, 'prepare_commit', cancelled)
    with pytest.raises(KeyboardInterrupt):
        world.run()
    assert world.phone() is None and world.releases() == world.tags() == []


def test_cancelled_after_the_switch_deletes_nothing(world, monkeypatch):
    switch = publish.switch

    def cancelled(*args):
        switch(*args)
        raise KeyboardInterrupt
    monkeypatch.setattr(publish, 'switch', cancelled)
    with pytest.raises(KeyboardInterrupt):
        world.run()
    assert world.phone() == 20270115


@pytest.mark.parametrize('first', [True, False])
@pytest.mark.parametrize('moment', ['/releases$', '/uploads/', '/git/trees', '/git/refs'])
def test_two_runs_racing(world, first, moment):
    """The other run does everything while this one is about to make one change."""
    if not first:
        world.run()
        world.write(rows(101))

    def other(path):
        if re.search(moment, path):
            world.github.on_change = None
            page, world.other = world.page, world.run()
            world.page = page
    world.github.on_change = other
    with pytest.raises((Stop, GitHubError)):
        world.run()
    assert world.phone() == world.other
    assert f'app-data-{world.other}' in world.tags()


def test_master_moving_meanwhile_does_not_matter(world):
    start = world.git('rev-parse', 'HEAD')
    build = publish.build

    def move(*args, **options):
        world.write(rows(105))
        return build(*args, **options)
    publish.build = move
    try:
        world.run()
    finally:
        publish.build = build
    manifest = json.loads(world.github.file('app-data', 'v1/manifest.json'))
    assert (manifest['source_commit'], manifest['counts']['commentary']) == (start[:10], 100)


# ---- deleting old releases

def add_release(world, tag, prerelease=True, draft=False):
    world.github.respond('POST', f'/repos/{REPO}/releases', {}, json.dumps(
        {'tag_name': tag, 'draft': draft, 'prerelease': prerelease}).encode(), '')
    if not draft:
        world.github.refs[f'refs/tags/{tag}'] = 'x'


def test_only_the_newest_three_stay_and_nothing_else_is_touched(world):
    others = ['latest', 'v1.0', 'app-data-old', 'my-app-data-20200101', 'app-data-202001011']
    for tag in others:
        add_release(world, tag, prerelease=tag != 'latest')
    add_release(world, 'app-data-20190101', prerelease=False)
    for n in range(5):
        world.write(rows(100 + n))
        world.run(DAY + datetime.timedelta(n))
    expected = sorted([*others, 'app-data-20190101', 'app-data-20270117', 'app-data-20270118', 'app-data-20270119'])
    assert world.releases() == world.tags() == expected
    assert 'Old releases deleted: 20270116.' in world.page
    assert world.phone() == 20270119


def test_the_release_phones_may_still_be_downloading_stays(world):
    world.run()
    for left_over in ('app-data-20270116', 'app-data-20270117'):
        add_release(world, left_over)
    world.write(rows(101))
    assert world.run() == 20270118 == world.phone()
    assert 'app-data-20270115' in world.releases()


def test_a_failure_while_deleting_does_not_undo_the_release(world):
    for n in range(3):
        world.write(rows(100 + n))
        world.run()
    world.write(rows(104))
    world.fail(7, 'before')
    assert world.run() == 20270118 == world.phone()
    assert 'Published' in world.page[0] and 'were not deleted' in world.page[-1]
    world.write(rows(105))
    world.run()
    assert len(world.releases()) == 3


def test_many_releases_are_read_page_by_page(world):
    for n in range(230):
        add_release(world, f'other-{n}')
    add_release(world, 'app-data-20270115')
    world.github.releases = dict(reversed(world.github.releases.items()))
    assert world.run() == 20270116


# ---- the rest

def test_unpack_refuses_what_the_app_refuses(tmp_path):
    import lzma
    data, path = b'some text ' * 1000, tmp_path / 'x.xz'

    def refused(content, message, size=len(data)):
        path.write_bytes(content)
        with pytest.raises(XzError, match=message):
            unpack(path, size)
    good = lzma.compress(data)
    path.write_bytes(good)
    assert unpack(path, len(data)) == hashlib.sha256(data).hexdigest()
    refused(good, 'more than', len(data) - 1)
    refused(good, 'expected', len(data) + 1)
    refused(good[:-20], 'cut short')
    refused(good + good, 'after the end')
    refused(good + b'\0\0\0\0', 'cut short|after the end')
    refused(lzma.compress(b'') , 'one block')
    big = lzma.compress(data, filters=[{'id': lzma.FILTER_LZMA2, 'dict_size': 128 << 20}])
    refused(big, 'cannot be unpacked')


def test_compile_data_ignores_this_folder():
    """It reads every .toml file in the repository, hidden folders included."""
    assert not list(HERE.rglob('*.toml'))


@pytest.mark.parametrize('line, flag', [('', 0), ('modern_author = true', 1), ('modern_author = false', 0)])
def test_compile_data_passes_on_who_is_modern(tmp_path, line, flag):
    """The app leaves out whoever is marked."""
    for name in ('compile_data.py', 'book_names.json'):
        (tmp_path / name).write_bytes((HERE.parents[1] / name).read_bytes())
    (tmp_path / 'Someone').mkdir()
    (tmp_path / 'Someone' / 'metadata.toml').write_text(f"default_year = 1950\nwiki = ''\nfather_category = ''\n{line}\n")
    (tmp_path / 'Someone' / 'John 1_1.toml').write_text("[[commentary]]\nquote = 'text'\n")
    subprocess.run([sys.executable, 'compile_data.py', 'sqlite', '-o', 'out.sqlite'], cwd=tmp_path, check=True, capture_output=True)
    with closing(sqlite3.connect(tmp_path / 'out.sqlite')) as db:
        assert db.execute('SELECT modern_author FROM father_meta').fetchall() == [(flag,)]


def test_the_command(world, monkeypatch, tmp_path, capsys):
    summary = tmp_path / 'summary.md'
    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(summary))
    monkeypatch.setenv('GITHUB_API_URL', world.github.url)
    monkeypatch.setenv('GITHUB_SERVER_URL', world.github.url)
    monkeypatch.setattr(publish, 'run', lambda github, repo, folder, page, dry, override, commit: page.append(
        f'{dry} {override} {commit} {github.may_write}'))
    assert publish.main(['--publish', '--override=  ', '--commit=']) == 0
    assert publish.main(['--dry-run', '--override=-why "not"? $(x)', '--commit=abc']) == 0

    def stop(*args):
        raise Stop('because')
    monkeypatch.setattr(publish, 'run', stop)
    assert publish.main(['--publish']) == 1
    text = summary.read_text()
    assert 'False None None True' in text and 'True -why "not"? $(x) abc False' in text
    assert 'nothing was published' in text and 'because' in text and '::error::because' in capsys.readouterr().out
    monkeypatch.delenv('GITHUB_TOKEN')
    with pytest.raises(SystemExit):
        publish.main(['--publish'])
