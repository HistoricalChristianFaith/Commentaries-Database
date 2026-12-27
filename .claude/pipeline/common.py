"""Shared by the pipeline's tools: KJV lookup, reading/cutting/appending commentary blocks, git, the `claude -p` job
runner, and the frame of a tool: a chapter's jobs, reviews, report, apply and command line. Standard library only."""
import argparse
import collections
import contextlib
import datetime
import fcntl
import functools
import hashlib
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import tomllib
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RUNS = HERE / 'runs'
DECISIONS = HERE / 'decisions.jsonl'
MODEL = 'claude-opus-5-6'
READ_EFFORT = 'high'
REVIEW_EFFORT = 'high'
ANSWER_ATTEMPTS = 3
MAX_REVIEWS = 4
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
SUMMARY_FOLDER = 'Summary'
# Modern authors, whose verses the owner chose by hand: never curated.
PROTECTED_FOLDERS = frozenset({'GK Chesterton', 'CS Lewis', 'JRR Tolkien'})


class ToolError(Exception):
    """Something a person must look at; the message says what."""


# ---------------------------------------------------------------- small things

def say(msg):
    print(f'{datetime.datetime.now():%H:%M:%S} {msg}', flush=True)


def sha16(s):
    return hashlib.sha256(s.encode('utf-8')).hexdigest()[:16]


def quote_hash(quote):
    """Same definition as compile_data.quote_hash."""
    return sha16(quote.strip())


@functools.lru_cache(maxsize=50_000)
def norm(s):
    """Lowercased words only: two quotes with the same norm are the same passage."""
    return ' '.join(re.sub(r'[^\w\s]', ' ', unicodedata.normalize('NFKC', s).lower()).split())


def squeeze(s):
    """For verbatim checks: no whitespace; quote marks, dashes and ellipses in one plain form."""
    s = re.sub('[\u2010-\u2015\u2212-]+', '-', s.replace('\u2026', '...'))
    return re.sub(r'\s+|\\(?=")', '', s.translate(str.maketrans('\u2018\u2019\u201c\u201d', '\'\'""')))


def find_span(text, phrase, whole_words=False):
    """Where `phrase` starts and ends in `text` (any whitespace between words); None unless it is there exactly once.
    With `whole_words` its last word may not be the beginning of a longer one."""
    marks = {"'": "['\u2018\u2019]", '\u2018': "['\u2018\u2019]", '\u2019': "['\u2018\u2019]",
             '"': '["\u201c\u201d]', '\u201c': '["\u201c\u201d]', '\u201d': '["\u201c\u201d]'}
    pattern = r'\s+'.join(''.join(marks.get(c, re.escape(c)) for c in w) for w in phrase.split())
    start = r'(?<!\w)' if re.match(r'\w', phrase.strip()) else ''
    end = r'(?!\w)' if whole_words and re.search(r'\w$', phrase.strip()) else ''
    hits = [m.span(1) for m in re.finditer(f'{start}(?=({pattern}){end})', text)] if pattern else []
    return hits[0] if len(hits) == 1 else None


def find_once(text, phrase):
    span = find_span(text, phrase)
    return span and span[0]


def nfc(s):
    """Names as git has them: macOS may give 'Vincent of L\u00e9rins' with the accent as its own character."""
    return unicodedata.normalize('NFC', s)


def write_atomic(path, data):
    """Write text or bytes through a temporary file in RUNS (same disk), so no reader sees half a file."""
    RUNS.mkdir(parents=True, exist_ok=True)
    tmp = RUNS / f'.tmp-{os.getpid()}-{threading.get_ident()}'
    tmp.write_bytes(data.encode('utf-8') if isinstance(data, str) else data)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    os.replace(tmp, path)


def write_json(path, obj):
    write_atomic(path, json.dumps(obj, ensure_ascii=False, indent=1))


def read_json(path, default=None):
    return json.loads(Path(path).read_text('utf-8')) if Path(path).is_file() else default


def read_jsonl(path):
    """The good lines of a JSONL file (a line cut short by a crash is skipped)."""
    out = []
    for line in Path(path).read_text('utf-8').splitlines() if Path(path).is_file() else []:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def git(*args, stdin=None):
    """Run git at the repo root; paths are always literal. Raises ToolError on failure."""
    r = subprocess.run(['git', '--literal-pathspecs', *args], cwd=ROOT, capture_output=True, text=True, input=stdin)
    if r.returncode:
        raise ToolError(f'git {args[0]} failed: {(r.stderr or r.stdout).strip()[:500]}')
    return r.stdout


def git_changes():
    """Paths with uncommitted changes, untracked files included."""
    out, items = [], iter(git('status', '--porcelain', '-z', '--untracked-files=all', '--no-renames').split('\0'))
    for item in items:
        if item:
            out.append(nfc(item[3:]))
    return out


def in_head(file, text):
    """Whether the last commit has a file with exactly this text ('' = no such file)."""
    r = subprocess.run(['git', 'show', f'HEAD:{file}'], cwd=ROOT, capture_output=True)
    return (r.stdout if r.returncode == 0 else b'') == text.encode('utf-8')


# ---------------------------------------------------------------- KJV

RANGE_RE = re.compile(r'(\d+)_(\d+)(?:-(\d+)(?:_(\d+))?)?')
# Filed under these names (CLAUDE.md), but kept under others in kjv.sqlite.
KJV_ALIASES = {('Daniel', 13): ('susanna', 1), ('Daniel', 14): ('belandthedragon', 1),
               ('Baruch', 6): ('epistleofjeremiah', 6)}


@functools.cache
def canonical_books():
    return json.loads((ROOT / 'book_names.json').read_text('utf-8'))['canonical_names']


def kjv_path():
    for p in (os.environ.get('KJV_SQLITE'), Path.home() / 'Desktop/Commentaries-Interface/kjv.sqlite',
              ROOT / '.claude/skills/fresh-import/scripts/kjv.sqlite'):
        if p and Path(p).is_file():
            return Path(p)
    raise ToolError('no kjv.sqlite found: set KJV_SQLITE')


class Bible:
    """KJV text and verse order of one book; verses are (chapter, verse)."""

    def __init__(self, book):
        con = sqlite3.connect(f'file:{urllib.parse.quote(str(kjv_path()))}?mode=ro', uri=True)
        ask = 'select txt_location, txt from bible_kjv where book=?'
        rows = con.execute(ask, (book.lower().replace(' ', ''),)).fetchall()
        self.text = {divmod(loc, 1_000_000): t.strip() for loc, t in rows}
        for (bk, chapter), (alias, c0) in KJV_ALIASES.items():
            if bk == book:
                for loc, t in con.execute(ask, (alias,)):
                    if loc // 1_000_000 == c0:
                        self.text.setdefault((chapter, loc % 1_000_000), t.strip())
        con.close()
        if not self.text:
            raise ToolError(f'no KJV text for {book}')
        self.book = book
        self.order = sorted(self.text)
        self.index = {v: i for i, v in enumerate(self.order)}

    def chapters(self):
        return sorted({c for c, _ in self.order})

    def around(self, a, b, n):
        """The verses from a to b with n more on either side."""
        return self.order[max(0, self.index[a] - n): self.index[b] + n + 1]


bible = functools.cache(Bible)


def parse_range(stem):
    """'Galatians 5_2-4' -> ('Galatians', (5, 2), (5, 4)); None if it isn't a verse filename."""
    book, _, rng = stem.rpartition(' ')
    m = RANGE_RE.fullmatch(rng)
    if book not in canonical_books() or not m:
        return None
    a = int(m[1]), int(m[2])
    b = (int(m[3]), int(m[4])) if m[4] else (a[0], int(m[3])) if m[3] else a
    return book, a, b


def range_name(book, a, b):
    tail = '' if a == b else f'-{b[1]}' if a[0] == b[0] else f'-{b[0]}_{b[1]}'
    return f'{book} {a[0]}_{a[1]}{tail}'


def tidy_range(s):
    """'Acts 1:2\u20134' or 'Acts 1_2-4.toml' -> 'Acts 1_2-4'; anything unreadable comes back as it was."""
    t = re.sub(r'\s*[\u2010-\u2015\u2212-]\s*', '-', s.strip().removesuffix('.toml'))
    pr = parse_range(re.sub(r'(\d):(\d)', r'\1_\2', t))
    return range_name(*pr) if pr else s.strip()


def range_problem(stem):
    """Why a stem is not a valid filing, or None."""
    pr = parse_range(stem)
    if not pr:
        return f'"{stem}" is not of the form "<Book> C_V" or "<Book> C_V-V" with a book name from book_names.json'
    book, a, b = pr
    for v in (a, b):
        if v not in bible(book).index:
            return f'"{stem}": {book} {v[0]}:{v[1]} is not a KJV verse'
    if b < a:
        return f'"{stem}" ends before it starts'
    if range_name(book, a, b) != stem:
        return f'"{stem}" must be written "{range_name(book, a, b)}"'
    return None


def overlap(stem1, stem2):
    p, q = parse_range(stem1), parse_range(stem2)
    return bool(p and q) and p[0] == q[0] and p[1] <= q[2] and q[1] <= p[2]


def target_problems(targets):
    if not targets:
        return ['"targets" is empty']
    bad = [x for x in map(range_problem, targets) if x]
    if bad:
        return bad
    if len(set(targets)) < len(targets):
        return ['a target is listed twice']
    return [f'"{a}" and "{b}" overlap: that would file the passage twice'
            for i, a in enumerate(targets) for b in targets[i + 1:] if overlap(a, b)]


def cv(v):
    return f'{v[0]}:{v[1]}'


# ---------------------------------------------------------------- blocks

BLOCK_START_RE = re.compile(r'^\[\[commentary\]\]', re.M)


def read_text(path):
    """A file's text with its line endings untouched; '' if there is no such file."""
    try:
        return path.read_bytes().decode('utf-8') if path.is_file() else ''
    except FileNotFoundError:
        return ''
    except (OSError, UnicodeDecodeError) as e:
        raise ToolError(f'{path}: cannot be read ({e})')


def split_blocks(text):
    """(what precedes the first block, [each block's text])."""
    starts = [m.start() for m in BLOCK_START_RE.finditer(text)] + [len(text)]
    return text[:starts[0]], [text[a:b] for a, b in zip(starts, starts[1:])]


def read_blocks(path):
    """The blocks of a commentary file; ToolError if anything in it is not a block (or a comment at its head)."""
    pre, blocks = split_blocks(read_text(path))
    if not blocks or any(x.strip() and not x.lstrip().startswith('#') for x in pre.splitlines()):
        raise ToolError(f'{path}: cannot be read: ' + ('text before the first block' if blocks else 'no commentary block in it'))
    return blocks


def parse_block(block_text, where=''):
    try:
        [fields] = tomllib.loads(block_text)['commentary']
        fields['quote'].strip()
        return fields
    except (ValueError, KeyError, AttributeError, TypeError) as e:
        raise ToolError(f'{where or "a block"}: cannot be read as a commentary block ({e})')


def cut_block(text, raw):
    """Take the first block equal to `raw` (trailing blank space aside) out of a file's text; the rest keeps
    its bytes. None if it isn't there."""
    pre, blocks = split_blocks(text)
    for i, b in enumerate(blocks):
        if b.rstrip() == raw.rstrip():
            rest = pre + ''.join(blocks[:i] + blocks[i + 1:])
            if i == len(blocks) - 1 and rest.strip():  # the blank lines that led to the cut block
                rest = rest.rstrip() + ('\r\n' if '\r\n' in rest else '\n')
            return rest
    return None


def append_block(text, raw):
    nl = '\r\n' if '\r\n' in (text or raw) else '\n'
    return (text.rstrip() + nl * 2 if text.strip() else '') + raw.rstrip() + nl


def replace_quote(raw, quote):
    """The block with another quote and every other byte kept (used for the pieces of a split)."""
    m = re.search(r'''^quote[ \t]*=[ \t]*('{3}.*?'{3,5}(?!')|"{3}(?:\\.|[^\\])*?"{3,5}(?!")|'[^'\r\n]*'|"(?:\\.|[^"\\])*")''',
                  raw, re.M | re.S)
    if not m:
        raise ToolError('no quote field found in a block to split')
    if "'''" in quote or quote.endswith("'") or re.search(r'[\x00-\x08\x0b-\x1f\x7f]', quote):
        value = json.dumps(quote, ensure_ascii=False).replace('\x7f', '\\u007F')
    else:
        value = f"'''\n{quote}\n'''"
        if '\r\n' in raw:
            value = value.replace('\n', '\r\n')
    out = raw[:m.start(1)] + value + raw[m.end(1):]
    old, new = parse_block(raw), parse_block(out)
    if new.pop('quote').strip() != quote.strip() or {k: v for k, v in old.items() if k != 'quote'} != new:
        raise ToolError('a block could not be split without changing it')
    return out


def set_title(raw, title):
    """The block, which has no source title (no such line, or an empty one), with this one; every other byte is kept."""
    value = json.dumps(title, ensure_ascii=False).replace('\x7f', '\\u007F')
    nl = '\r\n' if '\r\n' in raw else '\n'
    empty = re.finditer(r"""^source_title[ \t]*=[ \t]*(\"{3}\s*\"{3}|'{3}\s*'{3}|"[ \t]*"|'[ \t]*')""", raw, re.M)
    tries = [raw[:m.start(1)] + value + raw[m.end(1):] for m in empty] + [f'{raw.rstrip()}{nl}source_title={value}']
    want = {**parse_block(raw), 'source_title': title}
    for out in tries:  # what looks like the line may stand inside the quote
        try:
            if parse_block(out) == want:
                return out
        except ToolError:
            pass
    raise ToolError('a block could not be given a title without changing it')


def read_file(folder, f):
    """The blocks of one commentary file, as the tools pass them about."""
    texts, blocks, seen = read_blocks(f), [], collections.Counter()
    father = nfc(folder.name)
    for i, t in enumerate(texts):
        c = parse_block(t, f)
        raw = t.rstrip()
        seen[raw] += 1
        file = f'{father}/{f.name}'
        blocks.append({'id': sha16(f'{file}|{raw}|{seen[raw]}'), 'father': father, 'file': file,
                       'index': i, 'count': len(texts), 'stem': f.stem, 'raw': raw, 'quote': c['quote'].strip(),
                       'hash': quote_hash(c['quote']), 'url': c.get('source_url', ''), 'title': c.get('source_title', '')})
    return blocks


def which(b):
    """Which commentary of its file a block is (when read), by place and opening words."""
    words = b['quote'].split()
    place = f'commentary {b["index"] + 1} of {b["count"]}, ' if b.get('count', 1) > 1 else ''
    return f'{place}"{" ".join(words[:10])}{" ..." if len(words) > 10 else ""}"'


def father_folders():
    return sorted(p for p in ROOT.iterdir() if p.is_dir() and p.name != SUMMARY_FOLDER
                  and not p.name.startswith('.') and (p / 'metadata.toml').is_file())


# Finding one father's repeated passages among all his filings, quickly: texts are compared as bare a-z0-9 strings, and
# any run that two of them share for 2 * GRAM - 1 characters (20 words are always longer) holds a whole GRAM-long
# slice of the second one's grid. What that finds is then judged word by word by `relation`.
GRAM = 30
SHARED_WORDS = 20    # a run of this many words is a shared passage
EXCERPT_WORDS = 8    # a shorter text inside another is chance
_KEEP = b'abcdefghijklmnopqrstuvwxyz0123456789'
_DROP = bytes(c for c in range(256) if chr(c).lower().encode()[0] not in _KEEP or c > 127)


def _bare(quote):
    return unicodedata.normalize('NFKD', quote).encode('ascii', 'ignore').lower().translate(None, _DROP)


@functools.lru_cache(maxsize=None)
def _bare_blocks(path, mtime_ns, size):
    text = read_text(Path(path))
    if not text and not Path(path).exists():
        return ()
    return tuple(_bare(parse_block(b, path)['quote']) for b in read_blocks(Path(path)))


def father_index(father):
    """[(file, which block in it, bare text)] over every filing of one father."""
    out = []
    for f in sorted((ROOT / father).glob('*.toml')):
        if f.name != 'metadata.toml':
            try:
                s = f.stat()
            except FileNotFoundError:
                continue
            out += [(f, i, t) for i, t in enumerate(_bare_blocks(str(f), s.st_mtime_ns, s.st_size))]
    return out


def _quotes(path):
    """The quotes in a file, [] if it is gone since it was indexed."""
    return [parse_block(b, path)['quote'] for b in split_blocks(read_text(path))[1]]


def filings_of(index, quote):
    """Files (from a father_index) that hold the same text as `quote`."""
    bare = _bare(quote)
    return [f for f in dict.fromkeys(f for f, _, t in index if t == bare) if norm(quote) in map(norm, _quotes(f))]


@functools.lru_cache(maxsize=3000)
def _words(text):
    """(a text's words, where each stands in it, its runs of SHARED_WORDS words)."""
    at = [m.span() for m in re.finditer(r'\w+', text)]
    words = re.findall(r'\w+', unicodedata.normalize('NFC', text).lower())
    if len(words) != len(at):  # accents written as characters of their own
        at = [(0, len(text))] * len(words)
    return words, at, frozenset(zip(*(words[i:] for i in range(SHARED_WORDS))))


def relation(quote, other):
    """What `other` is to `quote`: (words for it, where the common part starts and ends in `other`), or None."""
    if norm(quote) == norm(other):
        return 'the same text', 0, len(other)
    (a, _, runs), (b, at, theirs) = _words(quote), _words(other)
    if min(len(a), len(b)) >= EXCERPT_WORDS:
        ja, jb = f' {" ".join(a)} ', f' {" ".join(b)} '
        if jb in ja:
            return 'an excerpt of this text', 0, len(other)
        if ja in jb:
            i = jb[:jb.index(ja)].count(' ')
            return 'a longer version, with all of this text', at[i][0], at[i + len(a) - 1][1]
    if runs.isdisjoint(theirs):
        return None
    hits = [i for i in range(len(b) - SHARED_WORDS + 1) if tuple(b[i:i + SHARED_WORDS]) in runs]
    shared = len({j for i in hits for j in range(i, i + SHARED_WORDS)})
    return (f'shares {shared} of its {len(b)} words with this text of {len(a)}',
            at[hits[0]][0], at[hits[-1] + SHARED_WORDS - 1][1])


def related(index, blocks):
    """{key: [(file, which block, relation)]} for one father's blocks [(key, file, which block, quote)]: his other
    filings of the same passage, in the order of the index."""
    bare = [_bare(q) for *_, q in blocks]
    first, more, short = {}, collections.defaultdict(set), []
    for n, s in enumerate(bare):
        if len(s) < 2 * GRAM:
            short.append(n)
        for i in range(len(s) - GRAM + 1):
            if first.setdefault(s[i:i + GRAM], n) != n:
                more[s[i:i + GRAM]].add(n)
    out, everything = {key: [] for key, *_ in blocks}, b' '.join(bare)
    for f, i, t in index:
        found = {n for n in short if bare[n] and bare[n] in t}
        if t and len(t) < 2 * GRAM and t in everything:
            found |= {n for n, s in enumerate(bare) if t in s}
        for p in range(0, len(t) - GRAM + 1, GRAM):
            gram = t[p:p + GRAM]
            if gram in first:
                found |= {first[gram]} | more.get(gram, set())
        found = [n for n in sorted(found) if blocks[n][1:3] != (f, i)]
        quotes = _quotes(f) if found else []
        for n in found:
            rel = relation(blocks[n][3], quotes[i]) if i < len(quotes) else None
            if rel:
                out[blocks[n][0]].append((f, i, rel[0]))
    return out


def at_target(father, target, quote, skip):
    """Lines on what a father has now in filings that overlap or touch a target, and what each is to `quote`.
    `skip` counts the (filing, block text) that are not to be shown."""
    skip = collections.Counter(skip)
    book, a, z = parse_range(target)
    near = bible(book).around(a, z, 1)
    files = [(pr[1:], f) for f in (ROOT / father).glob(f'{book} *.toml')
             if (pr := parse_range(f.stem)) and pr[1] <= near[-1] and near[0] <= pr[2]]
    rows = []
    for _, f in sorted(files):
        for raw in split_blocks(read_text(f))[1]:
            if skip[f.stem, raw.rstrip()] > 0:
                skip[f.stem, raw.rstrip()] -= 1
                continue
            c = parse_block(raw, f)
            text, rel = c['quote'].strip(), relation(quote, c['quote'].strip())
            if rel and rel[0] == 'the same text':
                shown = ''
            else:
                start, end = (max(0, rel[1] - 200), min(rel[2] + 200, rel[1] + 3000)) if rel else (0, 400)
                shown = (': "' + '[...] ' * (start > 0) + ' '.join(text[start:end].split())
                         + ' [...]' * (end < len(text)) + '"')
            rows.append(f'- {f.stem} ({c.get("source_title") or "no title"}), {rel[0] if rel else "another text"}{shown}')
    return rows or ['- nothing']


def writings_db():
    p = Path(os.environ.get('WRITINGS_DB') or ROOT.parent / 'Writings-Database')
    return p if p.is_dir() else None


def writings_path(url):
    """The local copy of a historicalchristian.faith source, or ''."""
    if not writings_db() or 'file=' not in (url or ''):
        return ''
    f = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get('file', [''])[0]
    p = writings_db() / urllib.parse.unquote(urllib.parse.unquote(f)).split('#')[0].lstrip('/')
    return str(p) if p.is_file() else ''


# ---------------------------------------------------------------- claude -p

RETRY_DELAYS = [5, 15, 45]
RATE_LIMIT_DELAYS = [60, 120, 240]
JOB_TIMEOUT = 45 * 60
# Any of these would bill an API account (or another provider) instead of the owner's plan.
BILLING_VARS = ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL', 'CLAUDE_CODE_USE_BEDROCK',
                'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY', 'CLAUDE_CODE_USE_ANTHROPIC_AWS')
SIGN_IN_VARS = ('CLAUDE_CONFIG_DIR', 'CLAUDE_CODE_OAUTH_TOKEN')
# "You've hit your weekly limit · resets Dec 22 at 6am (America/New_York)"
LIMIT_RE = re.compile(r"hit your [^.\n]{0,40}limit|usage limit|(?<!rate )(?<!context )limit reached|out of (?:\w+ )?usage", re.I)
RESET_RE = re.compile(r'resets\s+(?:at\s+)?([^\n]+)', re.I)


class UsageLimit(Exception):
    """The plan's limit is reached; the message is the reset time, or ''."""


class Stopped(Exception):
    """Not launched: the run is stopping."""


class JobFailed(Exception):
    pass


class Impossible(Exception):
    """A proposal that was sound when it was made, and no longer is."""


def unescape(x):
    """Agents sometimes write \\" for a plain " inside an answer's strings."""
    if isinstance(x, str):
        return x.replace('\\"', '"')
    if isinstance(x, list):
        return [unescape(y) for y in x]
    return {k: unescape(v) for k, v in x.items()} if isinstance(x, dict) else x


class Claude:
    """Runs read-only `claude -p` jobs. Once a usage limit is met it launches nothing more; kill() ends everything."""

    def __init__(self, model):
        self.model, self.log = model, None
        self.stop, self.limit = threading.Event(), None
        self.lock, self.procs = threading.Lock(), set()

    def _run(self, cmd, prompt):
        env = {k: v for k, v in os.environ.items()
               if k in SIGN_IN_VARS or not (k.startswith('CLAUDE') or k == 'AI_AGENT')}
        with self.lock:  # so that kill() can't miss a child being started
            if self.stop.is_set():
                raise Stopped()
            p = subprocess.Popen(cmd, cwd=ROOT, env=env, text=True, encoding='utf-8', start_new_session=True,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.procs.add(p)
        try:
            return p, *p.communicate(prompt, timeout=JOB_TIMEOUT)
        except subprocess.TimeoutExpired:
            self._kill(p)
            p.communicate()
            return p, '', f'timed out after {JOB_TIMEOUT} s'
        finally:
            with self.lock:
                self.procs.discard(p)

    @staticmethod
    def _kill(p):
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    def kill(self):
        with self.lock:
            self.stop.set()
            for p in self.procs:
                self._kill(p)

    def ask(self, name, prompt, schema, effort):
        """The job's structured answer. Transient errors are retried here; raises JobFailed, UsageLimit or Stopped."""
        cmd = ['claude', '-p', '--output-format', 'json', '--json-schema', json.dumps(schema), '--model', self.model,
               '--effort', effort, '--tools', 'Read,Grep,Glob', '--strict-mcp-config', '--no-session-persistence']
        if writings_db():
            cmd += ['--add-dir', str(writings_db())]
        attempt = 0
        while True:
            attempt += 1
            t0 = time.time()
            p, out, err = self._run(cmd, prompt)
            try:
                r = json.loads(out)
                assert isinstance(r, dict)
            except (ValueError, AssertionError):
                r = {'is_error': True, 'result': (err or out).strip()[-500:] or f'no output (exit {p.returncode})'}
            answer = r.get('structured_output')
            ok = p.returncode == 0 and not r.get('is_error') and isinstance(answer, dict)
            message = '' if ok else str(r.get('result') or r.get('subtype') or err).strip()[:500]
            use = r.get('usage') or {}
            self._log({'time': datetime.datetime.now().isoformat(timespec='seconds'), 'job': name, 'attempt': attempt,
                       'ok': ok, 'seconds': round(time.time() - t0, 1), 'input_tokens': use.get('input_tokens', 0),
                       'cache_tokens': use.get('cache_creation_input_tokens', 0) + use.get('cache_read_input_tokens', 0),
                       'output_tokens': use.get('output_tokens', 0), 'cost_usd': r.get('total_cost_usd', 0),
                       **({'error': message} if message else {})})
            if ok:
                return unescape(answer)
            status = r.get('api_error_status')
            if LIMIT_RE.search(message) and r.get('is_error') and status in (None, 403, 429):
                m = RESET_RE.search(message)
                with self.lock:
                    self.limit = self.limit or (m[1].strip() if m else '')
                    self.stop.set()
                raise UsageLimit(self.limit)
            if self.stop.is_set():
                raise Stopped()
            delays = RATE_LIMIT_DELAYS if status in (429, 529) else RETRY_DELAYS
            if status in (400, 401, 403, 404, 413) or attempt > len(delays):
                raise JobFailed(message)
            say(f'  {name}: {message[:120]}; trying again in {delays[attempt - 1]} s')
            self.stop.wait(delays[attempt - 1])

    def _log(self, row):
        if self.log:
            with self.lock, open(self.log, 'a', encoding='utf-8') as f:
                f.write(json.dumps(row, ensure_ascii=False) + '\n')

    def each(self, fn, items, jobs):
        """[fn(item) or the JobFailed / UsageLimit / Stopped it raised], `jobs` at a time, in order."""
        def guarded(item):
            try:
                return fn(item)
            except (JobFailed, UsageLimit, Stopped) as e:
                return e
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            try:
                return [f.result() for f in [pool.submit(guarded, x) for x in items]]
            except BaseException:  # Ctrl-C, or a bug: leave no child running
                self.kill()
                raise


# ---------------------------------------------------------------- one chapter of a tool

@contextlib.contextmanager
def lock(name, wait):
    RUNS.mkdir(parents=True, exist_ok=True)
    with open(RUNS / name, 'w') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if not wait:
                raise ToolError('another run is working on this chapter')
            say('waiting for another run to finish applying')
            fcntl.flock(f, fcntl.LOCK_EX)
        yield


class Chapter:
    """A chapter's run: read jobs, then a review of each proposal, then the apply. A "block" here is what one proposal is
    about, a dict with at least id, father, file and stem. A tool's own Chapter gives what is only named here:

    TOOL, HEADING, UNIT, PREFIX, PROMPTS, REVIEW_SCHEMA; scan() -> blocks; read_jobs() -> [(name, ...)];
    read(job) -> [(block, proposal)]; describe(proposal, block); review_packet(...); past_rulings(block);
    check_edit(answer, block, current) -> (proposal, problems); applier(outcomes); row(outcome);
    report_head/report_body/report_denied/tally for the report; dry_run()."""

    PREFIX = ''
    REVIEW_KEPT = ()  # fields of a reviewer's answer to keep beside the usual ones
    SECTIONS = [('Applied', ['applied'], True), ('Approved, not yet applied', ['approved'], True),  # of the report: title,
                ('For the owner: left as they are', ['unresolved', 'needs owner', 'stale', 'left'], True),  # statuses, in full?
                ('Denied', ['denied'], False)]

    @classmethod
    def options(cls, ap):
        """Add a tool's own options to the command line."""

    @classmethod
    def configure(cls, args):
        """Take them in."""

    def report_more(self, rows):
        """Lines of a tool's own for the report, after its sections."""
        return []

    def doubts(self, answer, proposal, block):
        """{kind: why a sound review is asked for once more}; each kind is asked about once."""
        return {}

    def __init__(self, book, number, claude, jobs):
        self.book, self.number, self.claude, self.jobs = book, number, claude, jobs
        self.name = f'{book} {number}'
        self.dir = RUNS / (self.PREFIX + self.name).replace(' ', '_')
        self.prompts = {k: (HERE / f'prompts/{f}.md').read_text('utf-8') for k, f in self.PROMPTS.items()}
        self.related, self.modern = {}, 0
        self.blocks = self.scan()

    def prepare(self):
        """Work needed only once there is something to read."""

    # -------- read

    def ask_parts(self, name, extra, prompt, head, shown, title, schema, judge):
        """{part: its answer}, asked for in one job and kept in the run folder; only the parts whose answer is bad are
        asked for again. `shown` is {part: its text in the packet}. judge(part, answer, the doubted result or
        None) gives (result, what is wrong, a doubt); after a doubt it is asked once more, which is no failure."""
        key = sha16('|'.join([self.claude.model, READ_EFFORT, prompt, head, *shown.values()]))
        path = self.dir / f'{name}.json'
        saved = read_json(path, {})
        if saved.get('key') != key:
            saved = {'key': key, **extra, 'answers': {}, 'problems': {}, 'doubted': {}}
        cached, failures = len(saved['answers']) == len(shown), collections.Counter()
        while todo := [k for k in shown if k not in saved['answers'] and failures[k] < ANSWER_ATTEMPTS]:
            again = ''.join(f'- {k}: {saved["problems"][k]}\n' for k in todo if k in saved['problems'])
            if again:
                again = f'\n## About an earlier answer for these blocks; answer them afresh\n{again}'
            answer = self.claude.ask(f'{self.name} {name}', f'{prompt}\n{head}{again}\n{title(todo)}\n\n'
                                     + '\n'.join(shown[k] for k in todo), schema, READ_EFFORT)
            for k in todo:
                result, bad, doubt = judge(k, answer, saved['doubted'].get(k))
                if bad:
                    failures[k] += 1
                    saved['problems'][k] = '; '.join(bad)
                    if failures[k] == ANSWER_ATTEMPTS and k in saved['doubted']:
                        saved['answers'][k] = saved['doubted'][k]
                elif doubt:
                    saved['doubted'][k] = result
                    saved['problems'][k] = doubt
                else:
                    saved['answers'][k] = result
            write_json(path, saved)
        if missing := [k for k in shown if k not in saved['answers']]:
            raise JobFailed('no valid answer for ' + '; '.join(f'{k}: {saved["problems"][k]}' for k in missing))
        return saved['answers'], cached

    # -------- review

    def tell(self, who, block, p, reason):
        return f'- {who}: {self.describe(p, block)}\n  Reason: {reason}'

    def review(self, item):
        """Send one proposal to fresh reviewers until one approves or denies it: its outcome."""
        block, first = item
        path = self.dir / f'review_{block["id"]}.json'
        saved = read_json(path, {'rounds': []})['rounds']
        current, rounds = first, []
        history = [self.tell('The reader proposed', block, first, first['reason'])]
        name, notes = f'{self.name} review {block["father"]}, {block["stem"]}', []
        while True:
            try:
                shown = self.review_packet(block, current, history, [first] + [r['proposal'] for r in rounds])
            except Impossible as e:
                status, notes = 'stale', [f'the database or the source page has changed, and this is no longer possible: {e}']
                break
            key = sha16('|'.join([self.claude.model, REVIEW_EFFORT, self.prompts['review'], shown]))
            n = len(rounds)
            if n < len(saved) and saved[n]['key'] == key:
                r = saved[n]
            else:
                r = {'key': key, **self.one_review(name, block, current, shown)}
            rounds.append(r)
            if r is not (saved[n] if n < len(saved) else None):
                saved = list(rounds)
                write_json(path, {'file': block['file'], 'first': first, 'rounds': rounds})
            if r['decision'] != 'edit':
                status = {'approve': 'approved', 'deny': 'denied'}[r['decision']]
                break
            current = r['proposal']
            history.append(self.tell(f'Reviewer {n + 1} changed it to', block, current, r['reason']))
            if len(rounds) == MAX_REVIEWS:
                status = 'unresolved'
                break
        say(f'{name}: {status} after {len(rounds)} review(s)')
        return {'block': block, 'proposal': current, 'status': status, 'first': first,
                'reviews': [{k: r[k] for k in ('decision', 'reason', 'proposal', *self.REVIEW_KEPT)} for r in rounds], 'notes': notes}

    def one_review(self, name, block, current, shown):
        rulings = self.past_rulings(block)  # not in the key: recording this chapter's outcomes must not undo its reviews
        prompt = f'{self.prompts["review"]}\n{shown}\n## Past rulings on this block\n' + ('\n'.join(rulings) or '(none)')
        problem, asked, failures = '', set(), 0
        while failures < ANSWER_ATTEMPTS:
            a = self.claude.ask(name, prompt + problem, self.REVIEW_SCHEMA, REVIEW_EFFORT)
            p, bad = None, [] if a['reason'].strip() else ['"reason" is missing']
            if a['decision'] == 'edit':
                p, bad = self.check_edit(a, block, current)
            if not bad:
                if not (doubts := {k: why for k, why in self.doubts(a, p, block).items() if k not in asked}):
                    return {'decision': a['decision'], 'reason': a['reason'].strip(), 'proposal': p,
                            **{k: a[k].strip() if re.search(r'\w', a[k]) else '' for k in self.REVIEW_KEPT}}
                asked |= set(doubts)  # asked once more, which is no failure
                bad = list(doubts.values())
            else:
                failures += 1
            problem = '\n\n## An earlier answer was not usable; judge it afresh\n- ' + '\n- '.join(bad)
        raise JobFailed('no valid review: ' + '; '.join(bad))

    # -------- the whole chapter

    STILL_GOOD = ()  # signatures of earlier prompts whose finished chapters are not to be read again

    def signature(self):
        return sha16('|'.join([self.claude.model, READ_EFFORT, REVIEW_EFFORT, *self.prompts.values()]))

    def still_good(self):
        return self.STILL_GOOD if self.claude.model == MODEL else ()  # another model was asked for: judge afresh

    def already_done(self):
        """Every block here was judged by a finished run (or put here by an applied proposal)."""
        r = read_json(self.dir / 'result.json', {})
        if r.get('status') != 'done' or r.get('signature') not in (self.signature(), *self.still_good()):
            return False
        known = {tuple(x) for x in r['covered']}
        known |= {tuple(x) for e in read_jsonl(DECISIONS) if e.get('tool') == self.TOOL
                  for x in e.get('now', [])}
        return all((b['file'], b['hash']) in known for b in self.blocks)

    def run(self, apply):
        """Exit code of the chapter."""
        self.claude.log = self.dir / 'jobs.jsonl'
        if self.already_done():
            say(f'{self.name}: already done; see {self.dir / "report.md"}')
            return 0
        jobs = self.read_jobs()
        say(f'{self.name}: {len(self.blocks)} blocks, {len(jobs)} read jobs')
        self.prepare()
        got = self.claude.each(self.read, jobs, self.jobs)
        if code := self.stopped([f'{self.name} {j[0]}' for j in jobs], got):
            return code
        items = [x for found in got for x in found]
        say(f'{self.name}: every {self.UNIT} read; {len(items)} proposals to review')
        outcomes = self.claude.each(self.review, items, self.jobs)
        if code := self.stopped([f'review of {b["file"]}' for b, _ in items], outcomes):
            return code
        if code := self.together(outcomes):
            return code
        if not apply:
            errors = []
            try:
                self.applier(outcomes).settle()
            except (ToolError, OSError) as e:
                errors = [f'would not apply: {e}']
            for o in outcomes:
                if o['status'] == 'approved':
                    o['notes'] = []
            self.write_result('reviewed', outcomes, errors)
            say(f'{self.name}: reviewed, not applied (--no-apply); see {self.dir / "report.md"}')
            return 0
        try:
            work = self.applier(outcomes)
            with lock('apply.lock', wait=True):
                work.run()
        except (ToolError, OSError) as e:
            if work.commit:
                say(f'{self.name}: APPLIED (commit {work.commit}), but recording it failed: {e}. '
                    'Run the same command to finish the record.')
                with contextlib.suppress(ToolError, OSError):
                    self.write_result('applied, but not recorded', outcomes, [str(e)], commit=work.commit)
                return 1
            for o in outcomes:
                if o['status'] == 'applied':  # planned, but not carried out
                    o.update(status='approved', now=[], notes=[])
            self.write_result('not applied', outcomes, [str(e)])
            say(f'{self.name}: NOT APPLIED: {e}')
            return 1
        say(f'{self.name}: done; see {self.dir / "report.md"}')
        return 0

    def together(self, outcomes):
        """A tool's own work on all the outcomes at once, before they are applied: 0, or the exit code of the chapter."""
        return 0

    def restore(self, journal):
        """Take what a tool put into its journal, for the record; the run that wrote it may have been cut off."""

    def stopped(self, names, results):
        if self.claude.stop.is_set():
            self.write_result('usage limit', [], [f'resets {self.claude.limit or "(time not given)"}'])
            return 3
        errors = [f'{n}: {r}' for n, r in zip(names, results) if isinstance(r, Exception)]
        for e in errors:
            say(f'FAILED {e}')
        if errors:
            self.write_result('failed', [r for r in results if isinstance(r, dict)], errors)
            return 1
        return 0

    def write_result(self, status, outcomes, errors=(), commit=None, covered=()):
        result = {'book': self.book, 'chapter': self.number, 'status': status, 'commit': commit,
                  'signature': self.signature(), 'blocks': len(self.blocks), 'errors': list(errors),
                  'counts': dict(collections.Counter(o['status'] for o in outcomes)),
                  'outcomes': [self.row(o) for o in outcomes], 'covered': list(covered)}
        write_atomic(self.dir / 'report.md', report(self, result))
        write_json(self.dir / 'result.json', result)


def report(chapter, r):
    rows = r['outcomes']
    out = [f'# {chapter.HEADING}: {chapter.name}', '', f'Status: {r["status"]}' + (f', commit {r["commit"]}' if r['commit'] else '')]
    out += [f'- {e}' for e in r['errors']]

    def section(title, statuses, full):
        chosen = [o for o in rows if o['status'] in statuses]
        if not chosen:
            return
        out.extend(['', f'## {title} ({len(chosen)})', ''])
        for o in chosen:
            if not full:
                out.append(f'- {chapter.report_denied(o)}. Denied: {" ".join(o["reviews"][-1]["reason"].split())}')
                continue
            out.append(f'- {chapter.report_head(o)}' + (f' ({o["status"]})' if len(statuses) > 1 else ''))
            out.extend(f'  - {x}' for x in chapter.report_body(o))
            out.extend(f'  - review {i}: {x["decision"]}: {x["reason"]}' + (f' (lost: {x["lost"]})' if x.get('lost') else '')
                       for i, x in enumerate(o['reviews'], 1))
            out.extend(f'  - note: {n}' for n in o['notes'])
    for title, statuses, full in chapter.SECTIONS:
        section(title, statuses, full)
    out += chapter.report_more(rows)
    log = read_jsonl(chapter.dir / 'jobs.jsonl')
    seconds = sum(x['seconds'] for x in log)
    out += ['', '## Stats', '', f'- {chapter.tally()}',
            f'- {len(log)} agent calls (failed or repeated ones included), {seconds / 60:.0f} agent-minutes',
            f'- tokens: {sum(x["input_tokens"] + x["cache_tokens"] for x in log):,} in, '
            f'{sum(x["output_tokens"] for x in log):,} out; reported cost ${sum(x["cost_usd"] or 0 for x in log):.2f} '
            '(list price; the plan is what pays)']
    return '\n'.join(out) + '\n'


# ---------------------------------------------------------------- apply

class Apply:
    """Applies a chapter's approved proposals: worked out and checked in memory first, then written and committed."""

    def __init__(self, chapter, outcomes):
        self.chapter, self.outcomes = chapter, outcomes
        self.before = {}  # file -> its text on disk ('' = none)
        self.commit = None

    def disk(self, file):
        if file not in self.before:
            self.before[file] = read_text(ROOT / file)
        return self.before[file]

    def journal(self, message, now, covered):
        files = {f: [self.disk(f), text if text.strip() else ''] for f, text in now.items() if text != self.disk(f)}
        return {'message': message, 'files': files, 'outcomes': self.outcomes, 'covered': covered}

    def conserve(self, gone, coming, now):
        """Nothing lost, nothing added, nothing else changed. `gone` counts the (file, block text) that leave; `coming`
        has the (norm of the quote, other fields) that reach each file."""
        for file, text in now.items():
            if text.strip():
                whole = tomllib.loads(text)
            pre0, old = split_blocks(self.disk(file))
            pre1, new = split_blocks(text)
            if text.strip() and len(whole['commentary']) != len(new):
                raise ToolError(f'check failed: {file} does not parse into its blocks')
            stay = collections.Counter(b.rstrip() for b in old)
            stay.subtract({raw: n for (f, raw), n in gone.items() if f == file})
            have = collections.Counter(b.rstrip() for b in new)
            if min(stay.values(), default=0) < 0 or any(have[b] < n for b, n in stay.items()):
                raise ToolError(f'check failed: a block of {file} would be lost')
            if new and pre0.strip() != pre1.strip():
                raise ToolError(f'check failed: the head of {file} would change')
            have.subtract(stay)
            for raw in have.elements():
                c = parse_block(raw)
                if (norm(c.pop('quote')), c) not in coming[file]:
                    raise ToolError(f'check failed: {file} would gain a block nobody proposed')
            texts = {norm(parse_block(b)['quote']) for b in new}
            if any(q not in texts for q, _ in coming[file]):
                raise ToolError(f'check failed: a passage did not reach {file}')

    def write(self, journal, put):
        files = journal['files']
        if staged := git('diff', '--cached', '--name-only').splitlines():
            raise ToolError('the git index has staged changes (commit or unstage them, then rerun): '
                            + ', '.join(staged[:5]))
        dirty = {p.split('/')[0] for p in git_changes()} & {f.split('/')[0] for f in files}
        if dirty:
            raise ToolError('uncommitted changes (another session at work?) in: ' + ', '.join(sorted(dirty)))
        if changed := [f for f, (before, _) in files.items() if read_text(ROOT / f) != before]:
            raise ToolError(f'{changed[0]} changed while applying')
        journal['head'] = git('rev-parse', 'HEAD').strip()
        old = {s: signal.signal(s, signal.SIG_IGN) for s in STOP_SIGNALS}  # a few seconds
        try:
            write_json(self.chapter.dir / 'journal.json', journal)
            try:
                for f, (_, after) in files.items():
                    put(f, after)
                for f, (_, after) in files.items():
                    if read_text(ROOT / f) != after:
                        raise ToolError(f'{f} was not written as planned')
                paths = '\0'.join(files)
                git('add', '-A', '--pathspec-from-file=-', '--pathspec-file-nul', stdin=paths)
                git('commit', '-q', '-m', journal['message'], '--pathspec-from-file=-', '--pathspec-file-nul',
                    stdin=paths)
                self.commit = 'HEAD'
            except BaseException:
                self.commit = committed(journal)
                if not self.commit:
                    put_back(self.chapter, journal)
                    raise
            self.commit = committed(journal) or self.commit
        finally:
            for s, handler in old.items():
                signal.signal(s, handler)


def put(file, text):
    path = ROOT / file
    if text:
        write_atomic(path, text)
    elif path.is_file():
        path.unlink()


def committed(journal):
    """The commit that holds a journal's changes (this tool's, or someone else's that took them along), or None."""
    since = f'{journal["head"]}..HEAD'
    for line in git('log', '--format=%H%x09%s', since).splitlines():
        if line.split('\t', 1)[1] == journal['message']:
            return line.split('\t')[0]
    if all(in_head(f, after) for f, (_, after) in journal['files'].items()):
        return git('log', '-1', '--format=%H', since, '--', *journal['files']).strip() or None
    return None


def put_back(chapter, journal):
    """Undo a half-made apply; refuses if someone else has changed one of its files since."""
    texts = {f: read_text(ROOT / f) for f in journal['files']}
    foreign = [f for f, t in texts.items() if t not in journal['files'][f]]
    for f, (before, after) in journal['files'].items():
        if texts[f] == after != before:
            put(f, before)
    git('reset', '-q', '--pathspec-from-file=-', '--pathspec-file-nul', stdin='\0'.join(journal['files']))
    if foreign:
        raise ToolError(f'an apply was undone except in {", ".join(foreign)}, changed since by someone else: settle '
                        f'by hand, then delete {chapter.dir / "journal.json"} (it has the earlier texts)')
    (chapter.dir / 'journal.json').unlink()


def finish(chapter, journal, commit):
    """Record a finished chapter; safe to repeat."""
    outcomes = journal['outcomes']
    chapter.restore(journal)
    known = {e.get('key') for e in read_jsonl(DECISIONS)}
    rows = [{**chapter.row(o), 'commit': commit} for o in outcomes]
    text = read_text(DECISIONS)
    new = ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows if r['key'] not in known)
    if new:
        with open(DECISIONS, 'a', encoding='utf-8') as f:
            f.write(('' if not text or text.endswith('\n') else '\n') + new)
    chapter.write_result('done', outcomes, commit=commit, covered=journal['covered'])
    (chapter.dir / 'journal.json').unlink(missing_ok=True)
    say(f'{chapter.name}: ' + (', '.join(f'{n} {s}' for s, n in sorted(collections.Counter(
        o['status'] for o in outcomes).items())) or 'no proposals') + (f'; commit {commit[:10]}' if commit else ''))


def recover(chapter):
    """Settle an apply that a crash cut off: finished if its commit was made, else undone (the run then redoes it)."""
    journal = read_json(chapter.dir / 'journal.json')
    if not journal:
        return
    if commit := committed(journal):
        say(f'{chapter.name}: the last run was cut off, but its changes are in commit {commit[:10]}; recording that')
        finish(chapter, journal, commit)
    else:
        say(f'{chapter.name}: the last run was cut off while applying; undoing that')
        put_back(chapter, journal)
    chapter.blocks = chapter.scan()


# ---------------------------------------------------------------- command line

def chapter_list(book, text):
    have = bible(book).chapters()
    if text == 'all':
        return have
    m = re.fullmatch(r'(\d+)(?:-(\d+))?', text)
    want = list(range(int(m[1]), int(m[2] or m[1]) + 1)) if m else []
    if not want or not set(want) <= set(have):
        raise ToolError(f'{book} has chapters {have[0]}-{have[-1]}: give one, a range like 5-8, or all')
    return want


def main(argv, doc, tool):
    """The command line of a tool; `tool` is its Chapter class."""
    ap = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('book')
    ap.add_argument('chapters', help='5, 5-8 or all')
    ap.add_argument('--jobs', type=int, default=6, help='agents at a time (default 6)')
    ap.add_argument('--dry-run', action='store_true', help='show the work, launch nothing')
    ap.add_argument('--no-apply', action='store_true', help='stop after the reviews; a later run without it applies')
    ap.add_argument('--model', default=MODEL)
    tool.options(ap)
    a = ap.parse_args(argv)
    tool.configure(a)
    billing = [v for v in BILLING_VARS if os.environ.get(v)]
    if a.jobs < 1 or a.book not in canonical_books():
        ap.error('--jobs must be 1 or more' if a.jobs < 1 else f'"{a.book}" is not a name in book_names.json')
    if not a.dry_run and billing:
        ap.error(f'{", ".join(billing)} is set, so the agents would not run on the plan: unset it')
    if not a.dry_run and not shutil.which('claude'):
        ap.error('no `claude` on the PATH')

    def interrupt(*_):
        for s in STOP_SIGNALS:  # one is enough: let the clean-up finish
            signal.signal(s, signal.SIG_IGN)
        raise KeyboardInterrupt
    for s in STOP_SIGNALS:
        if signal.getsignal(s) != signal.SIG_IGN:  # ignored under nohup
            signal.signal(s, interrupt)
    claude, code = Claude(a.model), 0
    try:
        chapters = chapter_list(a.book, a.chapters)
        for n in chapters:
            if a.dry_run:
                tool(a.book, n, claude, a.jobs).dry_run()
                continue
            claude = Claude(a.model)
            with lock(f'{tool.PREFIX}{a.book}_{n}.lock'.replace(' ', '_'), wait=False):
                try:
                    chapter = tool(a.book, n, claude, a.jobs)
                    chapter.dir.mkdir(parents=True, exist_ok=True)
                    with lock('apply.lock', wait=True):
                        recover(chapter)
                    result = chapter.run(not a.no_apply)
                except (ToolError, OSError) as e:
                    say(f'{a.book} {n}: FAILED: {e}')
                    result = 1
            if result == 3:
                say(f'plan usage limit reached; resets {claude.limit or "(time not given)"}. '
                    'Everything finished is kept: run the same command again then.')
                return 3
            code = max(code, result)
    except ToolError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        claude.kill()
        say('stopped; run the same command to go on from here')
        return 130
    return code
