#!/usr/bin/env python3
"""Tests of check_duplicates.py, each in its own throwaway repo with a fake `claude`. Run this file to run them in parallel."""
import json
import shutil
import subprocess
import sys
import time
import tomllib
import unittest
import unittest.mock
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import test_check_filing as filing
from test_check_filing import DENY, URL, block

import check_duplicates as cd
import common

RUNNER = filing.RUNNER.replace('check_filing', 'check_duplicates')
SITE = 'https://historicalchristian.faith/by_father.php?file='


def w(a, b, stem='word'):
    return ' '.join(f'{stem}{i}' for i in range(a, b))


def keep(label, *targets, starts='', ends='', **more):
    return {'from': label, **more, 'starts_with': starts, 'ends_with': ends, 'targets': list(targets)}


def source(file, starts, ends, *targets, title=''):
    return {'from': 'source', 'source_title': title, 'source_file': str(file), 'starts_with': starts, 'ends_with': ends, 'targets': list(targets)}


def proposal(labels, *filings, reason='the same passage', **more):
    return {'blocks': labels.split(), 'filings': list(filings), 'reason': reason, **more}


def found(labels, *filings, **more):
    """A reader's answer: these blocks are the same, and one arrangement for them."""
    return {'same': [labels.split()], 'proposals': [proposal(labels, *filings, **more)]}


def edit(*filings, reason='better so', **more):
    return {'decision': 'edit', 'reason': reason, 'filings': list(filings), **more}


class Dup(filing.Case):
    def setUp(self):
        super().setUp()
        self.db = self.top / 'writings'
        self.env['WRITINGS_DB'] = str(self.db)
        self.page('Abel/Homilies/One.html', '<article><h1>One</h1><p>' + w(0, 10) + '</p></article>')

    def page(self, name, html):
        p = self.db / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(html)
        return p

    def start(self, *args, patch='', chapter='4'):
        return subprocess.Popen([sys.executable, '-c', RUNNER, str(self.pipe), patch, 'Colossians', chapter, *args],
                                env=self.env, cwd=self.top, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def result(self, chapter=4):
        return json.loads((self.pipe / f'runs/dup_Colossians_{chapter}/result.json').read_text())

    def report(self):
        return (self.pipe / 'runs/dup_Colossians_4/report.md').read_text()

    def fields(self, file):
        return tomllib.loads((self.repo / file).read_text())['commentary']

    def twice(self, review=None, reader=None, **more):
        """One passage at 4:1-3 and again at 4:2; the reader takes the second one out."""
        self.put('Abel/Colossians 4_1-3.toml', block('First ' + w(0, 30)), block('bystander'))
        self.put('Abel/Colossians 4_2.toml', block('First ' + w(0, 30), url=''))
        self.plan({'First': reader or [found('B01 B03', keep('B01', 'Colossians 4_1-3'), **more)]}, {'First': review or [{}]})


class Tests(Dup):
    # ---- chunks

    def test_chunks(self):
        self.put('Abel/Colossians 4_1.toml', block('alone here'))
        self.put('Abel/Colossians 4_2-4.toml', block('chain one'))
        self.put('Abel/Colossians 4_4-6.toml', block('chain two'))
        self.put('Abel/Colossians 4_6.toml', block('chain three'))
        self.put('Abel/Colossians 4_9.toml', block('one file'), block('two blocks'))
        self.put('Abel/Colossians 3_24-4_1.toml', block('other chapter'))
        self.put('Abel/Colossians 4_17-18.toml', block('single too'))
        self.put('Basil/Colossians 4_2.toml', block('his only one'))
        self.put('CS Lewis/Colossians 4_2.toml', block('modern'), block('modern'))
        self.put('Summary/Colossians 4_2.toml', '[summary]\ntext="s"\n')
        self.assertIn('5 blocks in overlapping filings', self.go('--dry-run'))
        self.assertEqual(self.calls(), [])
        self.go()
        [c] = self.calls()
        self.assertEqual(c['labels'], [f'B0{i}' for i in range(1, 6)])
        for words in ('## Blocks B01 to B03', '## Blocks B04 to B05', 'chain three', '4:12 colossians 4:12 text'):
            self.assertIn(words, c['prompt'])
        for words in ('alone here', 'other chapter', 'single too', 'his only one', 'modern'):
            self.assertNotIn(words, c['prompt'])
        self.go(chapter='3')  # the group that starts in 3 and runs into 4 belongs to 3
        self.assertIn('alone here', self.calls()[-1]['prompt'])
        self.assertIn('other chapter', self.calls()[-1]['prompt'])
        self.assertEqual(self.commits(), ['files'])

    def test_big_chunk_never_cuts_a_group(self):
        for v in (1, 3, 5):
            self.put(f'Abel/Colossians 4_{v}.toml', block('x ' * 60), block('y ' * 60 * v))
        self.go(patch='check_duplicates.PACKET_CHARS = 750')
        self.assertEqual(sorted(len(c['labels']) for c in self.calls()), [2, 4])

    def test_what_the_script_sees(self):
        self.put('Abel/Colossians 4_1-3.toml', block(w(0, 60)))
        self.put('Abel/Colossians 4_2.toml', block(w(5, 40)), block('lead ' + w(30, 55) + ' then else'), block('nothing shared'))
        self.put('Abel/Colossians 4_3.toml', block(w(0, 60).upper()))
        self.go()
        text = self.calls('read')[0]['prompt']
        self.assertIn('B02 is an excerpt of this text; B03 shares 25 of its 28 words with this text of 60; B05 is the same text', text)
        self.assertEqual(text.count('B05 is'), 1)  # 4:3 and 4:2 don't overlap

    # ---- the reader's answers

    def test_a_missed_copy_is_asked_about_once_more(self):
        self.put('Abel/Colossians 4_1.toml', block(w(0, 30)), block('Extra ' + w(0, 30)))
        self.put('Abel/Colossians 4_3.toml', block(w(0, 9, 'x')), block(w(0, 9, 'x')))
        self.put('Abel/Colossians 4_5.toml', block('fine'), block('good'))
        none = {'same': []}
        self.plan({w(0, 30): [none, none], w(0, 9, 'x'): [none, found('B03 B04', keep('B03', 'Colossians 4_3'))]})
        self.go()
        self.assertEqual([c['labels'] for c in self.calls('read')], [['B01', 'B02', 'B03', 'B04', 'B05', 'B06'], ['B01', 'B02', 'B03', 'B04']])
        self.assertIn('did not put them in "same_as": B01 and B02', self.calls('read')[1]['prompt'])
        self.assertEqual(len(self.quotes('Abel/Colossians 4_1.toml')), 2)
        self.assertEqual(len(self.quotes('Abel/Colossians 4_3.toml')), 1)

    def bad_answer(self, answer, message):
        """The answer is refused with this message, and three of them fail the run."""
        self.plan({'First': [answer]})
        self.go(code=1)
        self.assertIn(message, self.result()['errors'][0])
        self.assertEqual((len(self.calls()), self.commits()), (3, ['files']))
        shutil.rmtree(self.pipe / 'runs')
        for f in (self.fake / 'calls').iterdir():
            f.unlink()

    def test_bad_answers(self):
        self.twice()
        one = keep('B01', 'Colossians 4_1-3')
        row = {'about': 'x', 'same_as': []}
        for answer, message in (
                ({'blocks': [{'id': 'B01', **row}, {'id': 'B02', **row}]}, 'B03: not answered'),
                ({'blocks': [{'id': k, **row} for k in ('B01', 'B02', 'B03', 'B03')]}, 'B03: answered more than once'),
                ({'blocks': [{'id': 'B01', 'about': 'x', 'same_as': ['B03']}, {'id': 'B02', **row}, {'id': 'B03', **row}]},
                 'B01 has B03 in "same_as", but B03 does not have B01'),
                ({'same': [['B01', 'B03']]}, 'give exactly one proposal'),
                ({'same': [['B01', 'B03']], 'proposals': [proposal('B01 B02 B03', one)]}, 'with just these in "blocks"'),
                ({'same': [['B01', 'B03']], 'proposals': [proposal('B01 B03', one)] * 2}, 'give exactly one proposal'),
                ({'proposals': [proposal('B01 B02', one)]}, 'is not for blocks that "same_as" ties together')):
            with self.subTest(message):
                self.bad_answer(answer, message)

    def test_bad_arrangements(self):
        self.twice()
        self.page('Abel/Two.html', 'the cat sat; the cat ran home at last')
        self.page('Basil/Theirs.html', w(0, 10))
        (self.db / 'Abel/link.html').symlink_to(self.db / 'Basil/Theirs.html')
        one = keep('B01', 'Colossians 4_1-3')
        for message, filings in (
                ('would leave no block', []),
                ('4:1, 4:3 would no longer have this passage', [keep('B03', 'Colossians 4_2')]),
                ('would still be one passage filed twice', [one, keep('B03', 'Colossians 4_1')]),
                ('have the same words under overlapping verses', [keep('B01', 'Colossians 4_1-3', ends='word10 word11'),
                                                                  keep('B01', 'Colossians 4_3', starts='word11 word12')]),
                ('is not a KJV verse', [keep('B01', 'Colossians 4_19')]),
                ('is in another book', [keep('B01', 'Colossians 4_1-3', 'John 1_1')]),
                ('overlap: that would file', [keep('B01', 'Colossians 4_1-3', 'Colossians 4_2')]),
                ('"from" must be one of B01, B03', [keep('B02', 'Colossians 4_1-3')]),
                ('"starts_with" must be there exactly once', [keep('B01', 'Colossians 4_1-3', starts='nowhere at all')]),
                ('"ends_with" comes before', [keep('B01', 'Colossians 4_1-3', starts='word9 word10', ends='word2 word3')]),
                ('own folder of the Writings-Database', [source('Abel/None.html', 'a b', 'c d', 'Colossians 4_1-3')]),
                ('own folder of the Writings-Database', [source('Basil/Theirs.html', 'word0', 'word9', 'Colossians 4_1-3')]),
                ('own folder of the Writings-Database', [source('Abel/../Basil/Theirs.html', 'word0', 'word9', 'Colossians 4_1-3')]),
                ('own folder of the Writings-Database', [source('Abel/link.html', 'word0', 'word9', 'Colossians 4_1-3')]),
                ('own folder of the Writings-Database', [source('/etc/hosts', 'word0', 'word9', 'Colossians 4_1-3')]),
                ('needs both', [source('Abel/Two.html', 'the cat sat', '', 'Colossians 4_1-3')]),
                ('"the cat" is not', [source('Abel/Two.html', 'the cat', 'at last', 'Colossians 4_1-3')]),
                ('"source_title" is needed', [source('Abel/Two.html', 'the cat sat', 'at last', 'Colossians 4_1-3')])):
            with self.subTest(message):
                self.bad_answer(found('B01 B03', *filings), message)
        self.bad_answer(found('B01 B03', one, reason=' '), '"reason" is missing')

    def test_only_the_bad_group_is_asked_again(self):
        self.twice()
        self.put('Abel/Colossians 4_9.toml', block('fine'), block('good'))
        self.plan({'First': [found('B01 B03'), found('B01 B03', keep('B01', 'Colossians 4_1-3'))]})
        self.go()
        self.assertEqual([c['labels'] for c in self.calls('read')], [['B01', 'B02', 'B03', 'B04', 'B05'], ['B01', 'B02', 'B03']])
        self.assertEqual(self.statuses(), ['applied'])

    def test_same_as_across_filings_that_do_not_overlap_is_ignored(self):
        self.put('Abel/Colossians 4_1-3.toml', block('First'))
        self.put('Abel/Colossians 4_1.toml', block('copy ' + w(0, 9)))
        self.put('Abel/Colossians 4_3.toml', block('copy ' + w(0, 9)))
        self.plan({'First': [{'same': [['B01', 'B03']]}]})
        self.go()
        self.assertEqual((len(self.calls()), self.commits()), (1, ['files']))

    def test_left_for_the_owner(self):
        self.twice(reader=[found('B01 B03', leave=True, reason='no source settles it')])
        self.go()
        self.assertEqual((self.statuses(), len(self.calls('review')), self.commits()), (['left'], 0, ['files']))
        self.assertIn('no source settles it', self.report().split('For the owner')[1])

    # ---- arrangements carried out

    def test_kept_block_keeps_its_bytes(self):
        odd = "[[commentary]]\nsource_url = 'u'   # a remark\nquote=\"\"\"\nHe said \\\"x\\\" ''' and \\\\ back, <i>so</i> " + w(0, 12) + '"""\ntime = 5\n'
        self.put('Abel/Colossians 4_1.toml', block('before'), odd, block('after'))
        self.put('Abel/Colossians 4_1-2.toml', '[[commentary]]\nquote="\'\'\' and \\\\ back, <i>so</i> ' + w(0, 12) + '"\n')
        self.plan({'back': [found('B02 B04', keep('B02', 'Colossians 4_1'), reason='it does not speak of 4:2')]})
        self.go()
        self.assertIsNone(self.quotes('Abel/Colossians 4_1-2.toml'))
        self.assertEqual((self.repo / 'Abel/Colossians 4_1.toml').read_text(), block('before') + '\n' + odd + '\n' + block('after'))
        self.clean()
        self.assertEqual(self.git('log', '-1', '--format=%B').strip(), 'check duplicates colossians 4: 1 passages were filed twice, '
                         '1 blocks removed, 0 re-cut from the source (each approved by its own reviewer)')
        [row] = self.decisions()
        self.assertEqual((row['tool'], row['status'], row['blocks']), ('check_duplicates', 'applied', ['B02', 'B04']))

    def test_two_identical_blocks_in_one_file(self):
        self.put('Abel/Colossians 4_1.toml', block('Twin ' + w(0, 9)), block('middle'), block('Twin ' + w(0, 9)))
        self.plan({'Twin': [found('B01 B03', keep('B01', 'Colossians 4_1'))]})
        self.go()
        self.assertEqual(sorted(self.quotes('Abel/Colossians 4_1.toml')), ['Twin ' + w(0, 9), 'middle'])
        self.assertIn('already done', self.go())

    def test_split_by_verse_and_widened(self):
        text = "It's \\ of one thing. " + w(0, 12) + '. \u201cThen ' + w(12, 24) + '\u201d (so).'
        self.put('Abel/Colossians 4_1-2.toml', block(text, extra='append_to_author_name=" (x)"\n'))
        self.put('Abel/Colossians 4_2-3.toml', block(text, url='', title=''))
        self.put('Abel/Colossians 4_9.toml', block('Alpha ' + w(0, 12, 'a')), block(w(0, 12, 'a')))
        self.plan({'one thing': [found('B01 B02', keep('B01', 'Colossians 4_1', ends='word10 word11'),
                                       keep('B01', 'Colossians 4_2-3', starts='Then word12'))],
                   'Alpha': [found('B03 B04', keep('B03', 'Colossians 4_9-10'))]})
        self.go()
        self.assertEqual(self.quotes('Abel/Colossians 4_1.toml'), ["It's \\ of one thing. " + w(0, 12) + '.'])
        self.assertEqual(self.fields('Abel/Colossians 4_2-3.toml'), [{'quote': '\u201cThen ' + w(12, 24) + '\u201d (so).\n',
                                                                    'source_url': URL, 'source_title': 'T', 'append_to_author_name': ' (x)'}])
        self.assertIsNone(self.quotes('Abel/Colossians 4_1-2.toml'))
        self.assertEqual(self.quotes('Abel/Colossians 4_9-10.toml'), ['Alpha ' + w(0, 12, 'a')])
        packet = next(c['prompt'] for c in self.calls('review') if 'Alpha' in c['prompt'])
        self.assertIn('- verses not filed now that would be: 4:10', packet)
        self.assertIn('No run of 6 of its 12 words would be missing', packet)

    def test_from_the_source(self):
        page = self.page('Abel/On All/Part 1, a.html', '<article class="writing"><h1>Part</h1>Front. <br/><br/>\n12. The <i>first</i> word&nbsp;is'
                         '<sup><a href="#fn1" id="r1">1</a></sup> good\'s ' + w(0, 10) + '.<br/><br/>\n<h2>Chapter II</h2>[p. 7] Second &amp; last ' + w(10, 20)
                         + '."<br/><br/>Beyond.<section class="notes"><hr/><span id="fn1">A note.</span></section></article>')
        url = SITE + 'Abel%2FOn%2520All%2FPart%25201%252C%2520a.html'
        self.put('Abel/Colossians 4_1.toml', block('First: ours ' + w(0, 10), url=url, title='On All 1', extra='time=5\n'),
                 block('theirs, longer'))
        self.put('Abel/John 1_1.toml', block('elsewhere', url=url, title='On All 1'))
        self.put('Basil/Colossians 4_1.toml', block('First: b one'), block('b two'))
        self.page('Basil/B.html', 'The new ' + w(0, 9) + '. End')
        self.plan({'ours': [found('B01 B02', source(page, 'The first word is good\u2019s', 'last word10 ' + w(11, 20), 'Colossians 4_1-2'))],
                   'b one': [found('B01 B02', source('Basil/B.html', 'The new', '<b>word8</b>', 'Colossians 4_1', title='B "title" \\'))]})
        self.go()
        [c] = self.fields('Abel/Colossians 4_1-2.toml')
        self.assertEqual(c, {'quote': "The first word is good's " + w(0, 10) + '.\n\nSecond & last ' + w(10, 20) + '."\n',
                             'source_url': url, 'source_title': 'On All 1'})  # not every block of the page has the time
        self.assertIsNone(self.quotes('Abel/Colossians 4_1.toml'))
        self.assertEqual(self.fields('Basil/Colossians 4_1.toml'), [{'quote': 'The new ' + w(0, 9) + '.\n', 'source_title': 'B "title" \\',
                                                                     'source_url': SITE + 'Basil%2FB.html'}])
        self.assertIn('2 passages were filed twice, 4 blocks removed, 2 re-cut', self.commits()[0])
        packet = next(c['prompt'] for c in self.calls('review') if 'First: ours' in c['prompt'])
        self.assertIn('Just before it: "Front." Just after it: "Beyond."', packet)

    def test_wording_that_differs_from_the_source(self):
        right = f'He began \u201c{w(0, 12)}\u201d in Jud\u00e6a [Acts 1:8], and founding churches there {w(12, 24)} to day at last'
        page = self.page('Abel/P.html', 'Start. ' + right.replace('Jud\u00e6a [Acts 1:8]', 'Jud\u00b5a').replace('founding', 'rounding')
                         .replace('\u201c', '"').replace('\u201d', '"').replace('to day', 'today'))
        other = 'Quite another version of it, with other words for all that he says, First of all'
        self.put('Abel/Colossians 4_1.toml', block(right), block('He began ' + w(0, 9)), block(other))
        self.plan({'He began': [found('B01 B02 B03', source(page, 'He began', 'today at last', 'Colossians 4_1', title='P'))]})
        self.go('--no-apply')
        self.go()
        packet = self.calls('review')[0]['prompt']
        self.assertIn('share most of their wording, but differ in these words:\n  - the source has "in Jud\u00b5a, and", B01 has "in Jud\u00e6a [Acts 1:8], and"\n'
                      '  - the source has "and rounding churches", B01 has "and founding churches"\n\n', packet)
        report = self.report().split('## Wording to check in the source')[1]
        self.assertIn(f'- Abel, Colossians 4_1: `{page}`\n  - the page has "in Jud', report)
        self.assertIn('  - the page has "and rounding churches", B01 has "and founding churches"\n', report)
        self.assertEqual(self.quotes('Abel/Colossians 4_1.toml')[0].count('rounding'), 1)  # never corrected by the script

    def test_wording_between_two_blocks_is_for_the_reviewer_only(self):
        self.put('Abel/Colossians 4_1.toml', block('First ' + w(0, 30)), block('First ' + w(0, 30).replace('word7 ', 'ward7 ')))
        self.plan({'First': [found('B01 B02', keep('B01', 'Colossians 4_1'))]})
        self.go()
        self.assertIn('- filing 1 has "word6 word7 word8", B02 has "word6 ward7 word8"', self.calls('review')[0]['prompt'])
        self.assertNotIn('Wording to check', self.report())

    # ---- source titles

    BARE = "[[commentary]]\nquote='''\nFirst: %s and more\nsource_title=\"\"\n'''\n%s"

    def untitled(self, line='', review=None, *answers):
        """A fuller copy without a title (B01, between two others) and a titled one of its beginning (B04)."""
        self.bare = self.BARE % (w(0, 20), line)
        self.put('Abel/Colossians 4_1.toml', self.bare, block('between'), block('last'))
        self.put('Abel/Colossians 4_1-2.toml', block(w(0, 20), title='ON IT 2.15.1'))
        self.plan({'First': list(answers)}, {'First': review or [{}]})
        return keep('B01', 'Colossians 4_1'), keep('B01', 'Colossians 4_1', source_title='On "It" \\')

    GONE = {'reason': '4:2 is not addressed'}

    def test_an_untitled_copy_takes_over_the_title(self):
        for line, now in (('', '%s'), ('source_title = ""  # none\ntime=4\n', 'source_title = %s  # none\ntime=4\n'),
                          ("source_url='u'\nsource_title=' '\n", "source_url='u'\nsource_title=%s\n")):
            with self.subTest(line):
                bare, titled = self.untitled(line)
                self.plan({'First': [found('B01 B04', titled, **self.GONE)]})
                self.commit()
                self.go()
                value = '"On \\"It\\" \\\\"'
                text = self.bare.removesuffix(line) + (now % value if line else f'source_title={value}\n')
                self.assertEqual((self.repo / 'Abel/Colossians 4_1.toml').read_text(), '\n'.join((text, block('between'), block('last'))))
                self.assertIsNone(self.quotes('Abel/Colossians 4_1-2.toml'))
                self.assertEqual(len(self.calls('read')), 1)
                packet = self.calls('review')[0]['prompt']
                for words in ('Colossians 4_1 (stays here; only its title is new)\ntitle: On "It" \\', '- B01 would stay as it is, but for its new title',
                              'B01 (Colossians 4_1) with the title "On "It" \\"'):
                    self.assertIn(words, packet)
                self.assertNotIn('would stand without one', packet)
                self.assertIn('with the title "On "It" \\"', self.report())
                self.clean()
                self.assertIn('already done', self.go())
                shutil.rmtree(self.pipe / 'runs')
                shutil.rmtree(self.repo / 'Abel')
                self.put('Abel/metadata.toml', '')
                for f in (self.fake / 'calls').iterdir():
                    f.unlink()

    def test_a_title_left_behind_is_asked_about_once(self):
        bare, titled = self.untitled()
        self.plan({'First': [found('B01 B04', bare, **self.GONE)] * 2})
        self.commit()
        self.go()
        self.assertEqual(len(self.calls('read')), 2)
        self.assertIn('B04 has a source title and goes, while B01 stays without one', self.calls('read')[1]['prompt'])
        self.assertIn('- B04 has a source title and would go, while filing 1 would stand without one', self.calls('review')[0]['prompt'])
        self.assertTrue((self.repo / 'Abel/Colossians 4_1.toml').read_text().startswith(self.bare))  # a second time it stands, byte for byte

    def test_a_missed_copy_and_a_left_title_are_each_asked_about(self):
        bare, titled = self.untitled()
        self.plan({'First': [{'same': []}, found('B01 B04', bare, **self.GONE), found('B01 B04', titled, **self.GONE)]})
        self.go()
        self.assertEqual((len(self.calls('read')), self.statuses()), (3, ['applied']))
        self.assertEqual(self.fields('Abel/Colossians 4_1.toml')[0]['source_title'], 'On "It" \\')

    def test_a_reviewers_edit_that_leaves_the_title_is_sent_back(self):
        bare, titled = self.untitled()
        self.plan({'First': [found('B01 B04', keep('B04', 'Colossians 4_1-2'))]},
                  {'First': [edit(bare, **self.GONE), edit(titled, **self.GONE), {}]})
        self.go()
        self.assertIn('B04 has a source title and goes, while B01 stays without one', self.calls('review')[1]['prompt'])
        self.assertEqual((len(self.calls('review')), self.fields('Abel/Colossians 4_1.toml')[0]['source_title']), (3, 'On "It" \\'))

    def test_a_title_on_a_cut_and_on_a_second_filing(self):
        self.untitled()
        self.plan({'First': [found('B01 B04', keep('B01', 'Colossians 4_1', 'Colossians 4_3', source_title='T'), **self.GONE)]})
        self.go()
        for v in (1, 3):
            self.assertEqual(self.fields(f'Abel/Colossians 4_{v}.toml')[0]['source_title'], 'T')
        self.assertEqual(self.quotes('Abel/Colossians 4_1.toml')[1:], ['between', 'last'])
        self.put('Basil/Colossians 4_1.toml', "[[commentary]]\nquote='''Second %s. End %s'''\n" % (w(0, 9), w(9, 20)), block(w(9, 20), title='W 1'))
        self.plan({'Second': [found('B01 B02', keep('B01', 'Colossians 4_1', starts='End word9', source_title='W'))]})
        self.commit()
        self.go()
        self.assertEqual(self.fields('Basil/Colossians 4_1.toml'), [{'quote': 'End ' + w(9, 20) + '\n', 'source_title': 'W'}])

    def test_titles_that_are_not_allowed(self):
        self.twice()
        self.bad_answer(found('B01 B03', keep('B01', 'Colossians 4_1-3', source_title='Other')), 'B01 has a title of its own')
        self.put('Abel/Colossians 4_1-3.toml', block('First ' + w(0, 30), title=''), block('bystander'))
        self.put('Abel/Colossians 4_2.toml', block('First ' + w(0, 30), title=' '))
        self.commit()
        self.plan({'First': [found('B01 B03', keep('B01', 'Colossians 4_1-3', source_title='Made up'))]})
        self.go(code=1)
        self.assertIn('for an untitled block when a titled one of the set is taken out', self.result()['errors'][0])

    def test_a_clash_with_a_block_outside_the_set(self):
        self.put('Abel/Colossians 4_1.toml', block('First ' + w(0, 9)), block('Short ' + w(0, 9)))
        self.put('Abel/Colossians 4_2.toml', block('Outside. First ' + w(0, 9)))
        self.plan({'First': [found('B01 B02', keep('B01', 'Colossians 4_1-2')), found('B01 B02', keep('B01', 'Colossians 4_1'))]})
        self.go()
        self.assertIn('another block of his, in Colossians 4_2 ("Outside. First', self.calls('read')[1]['prompt'])
        self.assertEqual(len(self.quotes('Abel/Colossians 4_1.toml')), 1)

    def test_two_proposals_that_clash_with_each_other(self):
        long = w(0, 30)
        self.put('Abel/Colossians 4_1.toml', block('First ' + long), block('first: ' + long))
        self.put('Abel/Colossians 4_3.toml', block('Third ' + long), block('third: ' + long))
        self.page('Abel/P.html', long + ' end')
        cut = [source('Abel/P.html', 'word0 word1', 'word28 word29', 'Colossians 4_1-2', title='P')]
        cut2 = [source('Abel/P.html', 'word0 word1', 'word28 word29', 'Colossians 4_2-3', title='P')]
        self.plan({'First': [found('B01 B02', *cut)], 'Third': [found('B03 B04', *cut2)]})
        self.go()
        self.assertEqual(sorted(self.statuses()), ['applied', 'needs owner'])
        self.assertIn('not applied beside the others: another block of his, in Colossians 4_1-2', self.report())
        self.assertEqual(len(self.quotes('Abel/Colossians 4_3.toml')), 2)

    # ---- reviewing

    def test_a_catena_quotation_is_not_our_translation(self):
        self.put('Abel/Colossians 4_1.toml', block('First ' + w(0, 20), url=SITE + 'Thomas%2520Aquinas%252Fx'), block(w(0, 20) + ' more'))
        self.plan({'First': [found('B01 B02', keep('B02', 'Colossians 4_1'))]})
        self.go()
        self.assertNotIn('no resulting block is', self.calls('review')[0]['prompt'].split('## What the script finds')[1])

    def test_review_packet_and_loop(self):
        self.put('Abel/Colossians 4_1-2.toml', block('First ' + w(0, 20), url=SITE + 'Abel%252Fx', title='Ours'))
        self.put('Abel/Colossians 4_2.toml', block('Only here he adds this one thing. ' + w(0, 20) + ' Odd end'), block('unrelated neighbour'))
        page = self.page('Abel/S.html', 'Only here he adds this one thing. ' + w(0, 20))
        cut = source(page, 'Only here he', 'word18 word19', 'Colossians 4_1-2', title='S')
        self.plan({'First': [found('B01 B02', keep('B02', 'Colossians 4_2'), reason='4:1 is not addressed')]},
                  {'First': [edit(keep('B02', 'Colossians 4_2'), reason='4:1 is not addressed'),
                             edit(keep('B01', 'Colossians 4_1-2'), keep('B02', 'Colossians 4_2')),
                             edit(keep('B01', 'Colossians 4_1-2')), edit(cut), {}]})
        self.go()
        one, two, three, four, five = [c['prompt'] for c in self.calls('review')]
        self.assertIn('that is "approve"', two)
        self.assertIn('that is "deny"', three)
        for words in ('- verses filed now that would no longer be: 4:1\n', 'B01 has the text of a historicalchristian.faith page in his own folder, but no resulting block has',
                      'B02 (Colossians 4_2) -> Colossians 4_2; take out B01 (Colossians 4_1-2)', 'filed under: Colossians 4_2 (left just as it is)',
                      '- Colossians 4_2 (T), another text: "unrelated neighbour"', 'The reader proposed: '):
            self.assertIn(words, one)
        self.assertIn('Of its 29 words, 7 stand in runs of 6 or more found in no resulting block:\n  - "Only here he adds this one thing"', four)
        self.assertIn('Reviewer 1 changed it to: B01 (Colossians 4_1-2) -> Colossians 4_1-2; take out B02', four)
        self.assertIn('Reviewer 2 changed it to: the source S.html (S) from "Only here he"', five)
        self.assertEqual(self.statuses(), ['applied'])
        self.assertEqual(self.quotes('Abel/Colossians 4_1-2.toml'), ['Only here he adds this one thing. ' + w(0, 20)])
        self.assertEqual(self.quotes('Abel/Colossians 4_2.toml'), ['unrelated neighbour'])

    def test_a_loss_is_asked_about_once_more_and_kept(self):
        self.twice(review=[{'lost': 'a point'}, {'lost': 'a point', 'reason': 'only a gloss'}])
        self.go()
        one, two = self.calls('review')
        self.assertIn('you approved, but wrote that this would be lost: "a point"', two['prompt'])
        self.assertEqual(self.statuses(), ['applied'])
        self.assertEqual(self.decisions()[0]['reviews'], [{'decision': 'approve', 'reason': 'only a gloss', 'proposal': None, 'lost': 'a point'}])
        self.assertIn('review 1: approve: only a gloss (lost: a point)', self.report())

    def test_an_approval_that_names_a_loss_never_stands_by_default(self):
        broken = edit(keep('B01', 'Colossians 4_19'))
        self.twice(review=[broken, broken, {'lost': 'a point'}, broken])
        self.go(code=1)
        self.assertIn('no valid review', self.result()['errors'][0])
        self.assertEqual((len(self.calls('review')), self.commits()), (4, ['files']))
        self.twice(review=[DENY])  # a rerun asks afresh
        self.go()
        self.assertEqual(self.statuses(), ['denied'])

    def test_a_loss_of_only_quote_marks_is_none(self):
        self.twice(review=[{'lost': ' "" '}])
        self.go()
        self.assertEqual((len(self.calls('review')), self.decisions()[0]['reviews'][0]['lost']), (1, ''))
        self.assertNotIn('(lost', self.report())

    def test_each_cut_has_its_own_title(self):
        page = self.page('Abel/P.html', w(0, 20) + '. ' + w(20, 40) + '.')
        self.put('Abel/Colossians 4_1-2.toml', block('First ' + w(0, 40)), block(w(0, 40)))
        self.plan({'First': [found('B01 B02', source(page, 'word0 word1', 'word18 word19', 'Colossians 4_1', title='P, 1'),
                                   source(page, 'word20 word21', 'word38 word39', 'Colossians 4_2', title='P, 2'))]})
        self.go()
        self.assertEqual([self.fields(f'Abel/Colossians 4_{v}.toml')[0]['source_title'] for v in (1, 2)], ['P, 1', 'P, 2'])
        self.assertIn('the source P.html (P, 2) from', self.report())

    def test_stale_after_an_edit_keeps_the_reviews(self):
        page = self.page('Abel/P.html', 'Head. ' + w(0, 30) + ' tail')
        self.twice(review=[edit(source(page, 'word0 word1', 'word28 word29', 'Colossians 4_1-3', title='P'), reason='from ours'), {'special': 'fail'}])
        self.go(code=1)
        self.page('Abel/P.html', 'All different now')
        self.go()
        [o] = self.result()['outcomes']
        self.assertEqual((o['status'], [x['decision'] for x in o['reviews']], self.commits()), ('stale', ['edit'], ['files']))
        for words in ('review 1: edit: from ours', 'no longer possible: filing 1'):
            self.assertIn(words, self.report())

    def test_a_loss_can_turn_the_answer(self):
        self.twice(review=[{'lost': 'a point'}, DENY])
        self.go()
        self.assertEqual((self.statuses(), self.commits()), (['denied'], ['files']))

    def test_a_cached_proposal_no_longer_possible_does_not_block_the_rest(self):
        page = self.page('Abel/P.html', 'Head. ' + w(0, 30) + ' tail')
        self.put('Abel/Colossians 4_1.toml', block('First ' + w(0, 9)), block(w(0, 9)))
        self.put('Abel/Colossians 4_5.toml', block('Fifth ' + w(0, 9)), block(w(0, 9)))
        self.put('Basil/Colossians 4_1.toml', block('Second ' + w(0, 9)), block(w(0, 9)))
        self.plan({'First': [found('B01 B02', source(page, 'word0 word1', 'word28 word29', 'Colossians 4_1', title='P'))],
                   'Fifth': [found('B03 B04', keep('B03', 'Colossians 4_5-6'))],
                   'Second': [found('B01 B02', keep('B01', 'Colossians 4_1'))]}, {'First': [{'special': 'fail'}]})
        self.go(code=1)
        self.page('Abel/P.html', 'All different now')
        self.put('Abel/Colossians 4_6.toml', block('Fifth ' + w(0, 9)))  # a copy came to a target outside the packet
        self.commit()
        self.go()
        self.assertEqual(len(self.calls('read')), 2)
        self.assertEqual(sorted(self.statuses()), ['applied', 'stale', 'stale'])
        self.assertIn('is no longer possible'.replace('is ', ''), self.report())
        self.assertEqual(self.quotes('Basil/Colossians 4_1.toml'), ['Second ' + w(0, 9)])
        self.assertEqual(len(self.quotes('Abel/Colossians 4_1.toml')), 2)
        self.go()
        self.assertEqual(len(self.commits()), 3)

    def test_whether_the_page_has_the_words(self):
        for name in ('One', 'Other'):
            self.page(f'Abel/{name}.html', w(0, 40))
        url = SITE + 'Abel%2FOne.html'
        self.put('Abel/Colossians 4_1.toml', block(w(0, 20), url=url), block(w(0, 14) + ' ' + w(0, 6, 'x'), url=url), block(w(0, 20, 'y'), url=url),
                 block('elsewhere'))
        self.go()
        text = self.calls('read')[0]['prompt']
        for has in (cd.PAGE_HAS, cd.PAGE_HAS_MOST, cd.PAGE_HAS_NOT):
            self.assertEqual(text.split('# PACKET')[1].count(f'Abel/One.html ({has})'), 1)

    def test_denied_and_unresolved_change_nothing(self):
        self.twice(review=[DENY])
        self.put('Basil/Colossians 4_1-3.toml', block('Second ' + w(0, 9)), block(w(0, 9)))
        plan = json.loads((self.fake / 'plan.json').read_text())
        plan['read']['Second'] = [found('B01 B02', keep('B01', 'Colossians 4_1-3'))]
        plan['review']['Second'] = [edit(keep('B01', f'Colossians 4_1-{n}')) for n in (4, 5, 6, 7, 8)]
        self.plan(plan['read'], plan['review'])
        self.go()
        self.assertEqual((sorted(self.statuses()), self.commits()), (['denied', 'unresolved'], ['files']))
        self.assertEqual(len(self.calls('review')), 5)
        self.put('Abel/Colossians 4_3.toml', block('new'))  # Abel is read again: his reviewer sees the ruling
        self.commit()
        self.go()
        last = self.calls('review')[-1]['prompt']
        self.assertIn('denied: B01 (Colossians 4_1-3) -> Colossians 4_1-3; take out B03 (Colossians 4_2). Its reason: the same passage '
                      'The last reviewer: it is fine', last)
        self.assertNotIn('Second', last)

    # ---- applying, stopping and resuming

    def test_no_apply_then_apply_then_rerun(self):
        self.twice()
        self.go('--no-apply')
        self.assertEqual((self.commits(), self.result()['status'], self.statuses()), (['files'], 'reviewed', ['approved']))
        self.go()
        self.assertEqual(self.quotes('Abel/Colossians 4_1-3.toml'), ['First ' + w(0, 30), 'bystander'])
        self.assertIsNone(self.quotes('Abel/Colossians 4_2.toml'))
        for _ in range(2):
            self.assertIn('already done', self.go())
        self.assertEqual((len(self.calls()), len(self.commits()), len(self.decisions())), (2, 2, 1))

    def test_stale_and_dirty(self):
        self.twice()
        self.commit()
        self.put('Abel/John 1_1.toml', block('someone else at work'))
        self.assertIn('another session at work', self.go(code=1))
        self.assertEqual((self.statuses(), self.result()['status']), (['approved'], 'not applied'))
        (self.repo / 'Abel/John 1_1.toml').unlink()
        self.go(patch='''
import subprocess
real = check_duplicates.Apply.run
def run(self):
    p = common.ROOT / "Abel/Colossians 4_2.toml"
    p.write_text(p.read_text().replace("word7", "changed"))
    subprocess.run(["git", "commit", "-qam", "theirs"], cwd=common.ROOT, check=True)
    real(self)
check_duplicates.Apply.run = run''')
        self.assertEqual((self.statuses(), self.commits()), (['stale'], ['theirs', 'files']))
        self.assertIsNotNone(self.quotes('Abel/Colossians 4_2.toml'))

    def test_usage_limit_and_billing(self):
        self.twice(review=[{'special': 'limit'}])
        self.go(code=3)
        self.twice()
        self.go()
        self.assertEqual((len(self.calls('read')), len(self.calls('review'))), (1, 2))
        self.env['ANTHROPIC_API_KEY'] = 'k'
        self.assertIn('ANTHROPIC_API_KEY', self.go(code=2))

    def crash(self, patch):
        self.twice()
        self.go(code=9, patch='import os\n' + patch)
        self.assertTrue((self.pipe / 'runs/dup_Colossians_4/journal.json').exists())
        self.go()
        self.assertEqual((len(self.commits()), len(self.decisions()), len(self.calls()), self.statuses()), (2, 1, 2, ['applied']))
        self.assertEqual(self.quotes('Abel/Colossians 4_1-3.toml'), ['First ' + w(0, 30), 'bystander'])
        self.assertIsNone(self.quotes('Abel/Colossians 4_2.toml'))
        self.clean()
        self.assertIn('already done', self.go())

    def test_crash_while_writing(self):
        self.crash('real = check_duplicates.put\ndef put(f, t):\n    real(f, t)\n    os._exit(9)\ncheck_duplicates.put = put')

    def test_crash_between_write_and_commit(self):
        self.crash(filing.Case.GIT.format('if a[0] == "commit": os._exit(9)\n    return real(*a, **k)'))

    def test_crash_just_after_commit(self):
        self.crash(filing.Case.GIT.format('out = real(*a, **k)\n    if a[0] == "commit": os._exit(9)\n    return out'))

    def test_check_catches_a_lost_block(self):
        self.twice()
        out = self.go(code=1, patch='common.cut_block = lambda text, raw: common.split_blocks(text)[0]\n'
                      'real = check_duplicates.Apply.leaving\n'
                      'check_duplicates.Apply.leaving = staticmethod(lambda o: list(o["block"]["labels"].values())[:1])')
        self.assertIn('would be lost', out)
        self.clean()

    def test_the_two_tools_keep_apart(self):
        self.twice()
        self.go()
        self.plan()
        filing.Case.start(self).communicate(timeout=50)  # the filing check reads the verse as if nothing had been decided
        prompts = [c['prompt'] for c in self.calls() if c['prompt'].startswith('# Filing reader')]
        self.assertEqual(len(prompts), 1)
        self.assertTrue((self.pipe / 'runs/Colossians_4/result.json').exists())


class Pure(unittest.TestCase):
    def test_page_text(self):
        for page, text in (
                ('<p>One <i>two</i>\n three.</p>\n<p>Four</p>', 'One two three.\n\nFour'),
                ('a line<br/>next<br><br>\n\nnew', 'a line\nnext\n\nnew'),
                ('the 4<sup>th</sup> day<sup>3</sup>, x<sup><a href="#fn2">[b]</a></sup>.', 'the 4th day, x.'),
                ('He |12 said [p. 3] this [xiv.] and [so] [[108]] on (p. 92) 5.', 'He said this and [so] on 5.'),
                ('3. Now<br/><br/>[\u00a71] "Then<br/><br/>12 men<br/><br/>1230. And', 'Now\n\n"Then\n\n12 men\n\nAnd'),
                ('And<br/><br/>1 Cor. 12:24. a [1 John 2:18]<br/>[2 St. Peter 1] x<br/>3 Kings<br/>1 John 1:1', 'And\n\n1 Cor. 12:24. a [1 John 2:18]\n'
                 '[2 St. Peter 1] x\n3 Kings\n1 John 1:1'),
                ('(Ps 44 [45]:6) and Ps 13 [14], [ill] as [l.2], 9|2 in. so,[4] he [ix] said."[5] Psalm [109] Yes', '(Ps 44 [45]:6) and Ps 13 [14], [ill] as [l.2], '
                 '9|2 in. so, he said." Psalm [109] Yes'),
                ('Ver. 16. "For<br/><br/>Verse 3, 4. And<br/>Vers. 5-7: So<br/>Ver. 2 "In<br/>(Ver. 8) By<br/>Verse 3 says so<br/>as in ver. 9. Now<br/>Ver. 1 John 1:5',
                 '"For\n\nAnd\nSo\n"In\n(Ver. 8) By\nVerse 3 says so\nas in ver. 9. Now\nVer. 1 John 1:5'),
                ('Maker<sup>5</sup>of<sup><a href="#fn6">6</a></sup>, <i>all</i><sup>7</sup><i>things</i><sup>8</sup>\u201cyes\u201d<sup>9</sup>.',
                 'Maker of, all things \u201cyes\u201d.'),
                ('<table><tr><th>One</th><td>two</td><td>three</td></tr></table>', 'One\n\ntwo\n\nthree'),
                ('<br/>'.join(('x', '1 Kgdms 2:1', '1 Cor11:25', '1 Clement', '1 Enoch', '2 Baruch', '12 Apostles', '12 Corruption')),
                 'x\n1 Kgdms 2:1\n1 Cor11:25\n1 Clement\n1 Enoch\n2 Baruch\n12 Apostles\nCorruption'),
                ('M<sup>c</sup>Crindle, fol. 4<sup>a</sup>, weary<sup>l</sup>?', 'McCrindle, fol. 4a, weary?'),
                ('<h3>Sermon 5\n\n' + w(0, 30) + '\n\nnext</h3>on <h2>Title\n\nshort</h2>end', w(0, 30) + '\n\nnext\n\non\n\nend'),
                ('SECTION XII.<br/>Text &lt;x&gt; &quot;q&quot;', 'Text <x> "q"'),
                ('Body<section class="notes"><hr/>note</section>', 'Body')):
            self.assertEqual(cd.page_text(page), text)

    def test_lost_words(self):
        kept = w(0, 20)
        self.assertEqual(cd.lost_words(kept, [kept]), [])
        self.assertEqual(cd.lost_words(w(0, 10) + ' ' + w(0, 5, 'x') + ' ' + w(10, 20), [kept]), [])
        self.assertEqual(cd.lost_words(w(0, 10) + '. ' + w(0, 6, 'X') + '! ' + w(10, 20), [kept]), [(6, w(0, 6, 'X'))])
        self.assertEqual(cd.lost_words(w(0, 100, 'y'), [kept])[0][0], 100)


    def test_differences(self):
        text = w(0, 40)
        self.assertEqual(cd.differences(text, text.upper().replace('WORD5 ', 'WORD5,\u2014"')), [])
        self.assertEqual(cd.differences(text, text.replace('word5 ', '')), [('word4 word5 word6', 'word4 word6', False)])
        self.assertEqual(cd.differences(text, text.replace(w(5, 12), '...')), [])           # an omission, not a word
        self.assertEqual(cd.differences(text, w(0, 9) + ' ' + w(0, 31, 'x')), [])           # another translation
        self.assertEqual(cd.differences(text, 'x y ' + text + ' z'), [])                    # an excerpt of the other
        self.assertEqual(cd.differences('', text), [])

    def test_differences_that_say_nothing(self):
        text = w(0, 12) + ' ever. But thou hast heard, he saith, who believeth and sitteth on thy seat ' + w(12, 30)
        for other in (text.replace('ever. But', 'ever. 5. But'), text.replace('ever.', 'ever (Rom. viii. 3).'), text.replace('ever.', 'ever, Ps. 109:8.'),
                      text.replace('ever.', 'ever, ver. 5.'), text.replace('ever.', 'ever7.'), text.replace('ever. ', 'ever.\n\nII. '), text.replace('ever.', 'ever [al. always].'), text.replace('But', '(d) But'),
                      text.replace('thou hast', 'you have').replace('saith', 'says').replace('believeth', 'believes').replace('sitteth', 'sits').replace('thy', 'your')):
            self.assertEqual(cd.differences(text, other), [], other)
            self.assertEqual(cd.differences(other, text), [], other)

    def test_near_words_come_first_and_alone_in_a_revision(self):
        text = w(0, 10) + ' one great and ' + w(10, 60)
        other = text.replace('great', 'splendid').replace('word20 ', 'anti ')
        text = text.replace('word20 ', 'and ')
        self.assertEqual([near for *_, near in cd.differences(text, other)], [False, True])
        group = {'labels': {'B01': {'quote': other}}}
        [found] = cd.wordings(group, [{'origin': '/P.html', 'in_place': False, 'n': 1, 'quote': text}])
        self.assertEqual([d[0] for d in found['differences']], ['word19 and word21', 'one great and'])
        for n in range(24, 56, 8):  # many other words changed: a revision
            other = other.replace(f'word{n} ', f'quite{n * 1111}else ')
        self.assertEqual(cd.differences(text, other), [('word19 and word21', 'word19 anti word21', True)])
        for a, b, near in (('and', 'land', True), ('gain', 'again', True), ('jud\u00b5a', 'judaea', True), ('rounding', 'founding', True),
                           ('is', 'was', False), ('', 'a', False), ('great', 'splendid', False)):
            self.assertEqual(cd.close(a, b), near, (a, b))

    def test_a_long_list_of_wordings_is_cut(self):
        lines = cd.show_wording({'differences': [(str(i), 'x', ['B01', 'B02']) for i in range(cd.WORDINGS + 3)]}, 'the page', '')
        self.assertEqual((len(lines), lines[0], lines[-1]), (cd.WORDINGS + 1, '- the page has "0", B01 and B02 have "x"', '- and 3 more'))

    def test_set_title(self):
        raw = "[[commentary]]\r\nsource_title = ''\r\nquote='''\r\nsource_title=\"\"\r\n'''"
        self.assertEqual(common.set_title(raw, 'A'), raw.replace("= ''", '= "A"'))
        raw = raw.replace("source_title = ''\r\n", '')
        self.assertEqual(common.set_title(raw, 'A'), raw + '\r\nsource_title="A"')
        with self.assertRaises(common.ToolError):
            common.set_title(raw + '\r\nsource_title="B"', 'A')

    def test_stretch_takes_whole_words(self):
        text = 'take the wordiness out, and take the word in'
        self.assertEqual(cd.stretch(text, 'and take', 'take the word'), ((24, 41), []))
        self.assertIsNone(common.find_once(text, 'take the word'))  # as check_filing has it

    def test_fields_of_a_new_block(self):
        url = SITE + 'Abel%2FOne.html'
        group = {'father': 'Abel', 'labels': {'B01': {'raw': block('x', url=url + '#p5', extra='append_to_author_name=" (y)"\ntime=4\n'), 'quote': 'x'}}}
        f = {'from': 'source', 'source_file': 'P', 'starts_with': 'one', 'ends_with': 'two', 'source_title': '', 'targets': []}
        known = [{'source_url': url, 'source_title': 'T', 'append_to_author_name': ' (y)', 'time': 5}]
        with unittest.mock.patch.multiple(cd, source_path=lambda *a: 'P', source_text=lambda p: 'one two', cited=lambda *a: known, is_page=lambda *a: True):
            made, bad = cd.cut_filing(f, group)
            self.assertEqual(cd.fields_of(cd.cut_filing({**f, 'source_title': 'T, 2'}, group)[0])['source_title'], 'T, 2')
        self.assertEqual((cd.fields_of(made), bad), ({'source_url': url, 'source_title': 'T', 'append_to_author_name': ' (y)'}, []))

    def test_what_a_reason_names(self):
        class Bible:
            order = [(c, v) for c in (4, 5) for v in range(1, 10)]
        with unittest.mock.patch.object(cd, 'bible', lambda b: Bible):
            for reason, verses in (('B02 at 4:3-9 is fuller', set()), ('B02 (4:3) and the filing at 4_3 go', set()), ('4:3 is not addressed', {(4, 3)}),
                                   ('4:4-5 are not', {(4, 4), (4, 5)}), ('B02 stays at 4:3-9; 4:8 is not addressed', {(4, 8)})):
                self.assertEqual(cd.named(reason, 'X', {((4, 3), (4, 9)), ((4, 3), (4, 3))}), verses, reason)


def main():
    only = sys.argv[1] if len(sys.argv) > 1 else ''
    # (Tests also has those of the filing check, by its parent)
    tests = [c(name) for c in (Tests, Pure) for name in vars(c) if name.startswith('test') and only in f'{c.__name__}.{name}']
    t0 = time.time()

    def one(test):
        r = unittest.TestResult()
        test.run(r)
        return r
    with ThreadPoolExecutor(8) as pool:
        bad = [x for r in pool.map(one, tests) for x in r.failures + r.errors]
    for test, trace in bad:
        print(f'FAIL {test.id()}\n{trace}')
    print(f'{len(tests) - len({t.id() for t, _ in bad})} of {len(tests)} passed in {time.time() - t0:.1f} s')
    return bool(bad)


if __name__ == '__main__':
    sys.exit(main())
