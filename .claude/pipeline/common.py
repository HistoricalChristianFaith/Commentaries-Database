"""Shared by the pipeline's tools: KJV lookup, reading/cutting/appending commentary blocks, git, and the
`claude -p` job runner. Standard library only."""
import collections
import datetime
import functools
import hashlib
import json
import os
import re
import signal
import sqlite3
import subprocess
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
